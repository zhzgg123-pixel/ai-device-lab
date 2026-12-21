"""Direct Antigravity CLI boundary. Never starts a login, OAuth or interactive prompt."""

from __future__ import annotations
import json, queue, re, subprocess, tempfile, threading, time
from pathlib import Path
from .codex_io import ModelError
from .runtime import agy_path, version, child_env, run_read, FLAGS


def catalogue():
    try:
        path = agy_path()
        p = run_read([path, "models"], 20)
    except (OSError, subprocess.TimeoutExpired):
        return {"ready": False, "models": [], "reason": "未检测到可用的 Antigravity CLI 或目录读取超时"}
    text = p.stdout + "\n" + p.stderr
    versions = sorted(
        set(re.findall(r"\bgemini-(?:[0-9][A-Za-z0-9.-]*|helium-[A-Za-z0-9.-]*)[A-Za-z0-9]\b", text))
    )
    auth_needed = "please sign in" in text.lower() or "not signed in" in text.lower()
    return {
        "ready": bool(versions) and p.returncode == 0 and not auth_needed,
        "models": versions if not auth_needed else [],
        "client": version(path),
        "vision": [],
        "reason": "请在自己的终端运行 agy 完成登录，然后刷新模型列表"
        if auth_needed
        else ("未能取得可用的 Gemini 型号" if not versions or p.returncode else ""),
    }


def active_image_models(available, cwd):
    """Inspect a separate empty ACP session, without a prompt or any model switch."""
    from .acp import Client

    try:
        with tempfile.TemporaryDirectory(dir=cwd) as scratch:
            client = Client(scratch, timeout=22)
            try:
                _, session = client.start_session()
                active = session.get("models", {}).get("currentModelId")
                return [active] if client.can_image and active in available else []
            finally:
                client.close()
    except Exception:
        return []


def infer(*, model, prompt, schema, cwd, timeout=160, cancel=None, images=(), effort="medium"):
    info = catalogue()
    if not info["ready"]:
        raise ModelError(info["reason"], kind="auth")
    if model not in info["models"] or not model.startswith("gemini-"):
        raise ModelError("此 Gemini 型号不在 agy 当前可用目录中，未切换其它模型", kind="mismatch")
    if images:
        from .gemini_image import infer_image

        return infer_image(
            model=model,
            prompt=prompt,
            schema=schema,
            cwd=cwd,
            timeout=timeout,
            cancel=cancel,
            images=images,
        )
    started = time.monotonic()
    receipt = {
        "via": "agy-cli",
        "client": info["client"],
        "requested": model,
        "actual": None,
        "effort": model.rsplit("-", 1)[-1],
        "images": 0,
    }
    settings = {
        "permissions": {
            "deny": ["command(regex:.*)", "read_file(*)", "write_file(*)", "read_url(*)", "mcp(*/*)"]
        }
    }
    path = Path(cwd)
    path.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=path) as temp:
        args = [
            agy_path(),
            "--input-format",
            "stream-json",
            "--output-format",
            "stream-json",
            "--model",
            model,
            "--mode",
            "plan",
            "--disable-slash-commands",
            "--settings",
            json.dumps(settings),
            "--print-timeout",
            str(int(timeout)) + "s",
        ]
        if schema:
            file = Path(temp) / "schema.json"
            file.write_text(json.dumps(schema, ensure_ascii=False), "utf8")
            args += ["--json-schema", str(file.resolve())]
        p = subprocess.Popen(
            args,
            cwd=temp,
            env=child_env(),
            creationflags=FLAGS,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        inbox = queue.Queue()

        def reader():
            try:
                for line in p.stdout:
                    try:
                        inbox.put(json.loads(line))
                    except ValueError:
                        continue
            finally:
                inbox.put(None)

        read = threading.Thread(target=reader, daemon=True)
        read.start()

        def stop(msg, kind):
            raise ModelError(msg, kind=kind, receipt=receipt)

        try:
            data = {
                "event": "user",
                "message": {
                    "content": "你是独立测试专家。只能阅读本轮材料，不允许访问文件、命令、网址、工具或其它会话。仅返回结论，不输出思维过程。\n"
                    + prompt
                },
            }
            p.stdin.write(json.dumps(data, ensure_ascii=False).encode() + b"\n")
            p.stdin.flush()
            while True:
                if cancel and cancel():
                    stop("用户中断 agy 调用", "cancelled")
                if time.monotonic() - started > timeout:
                    stop("agy 调用超时", "timeout")
                try:
                    event = inbox.get(timeout=0.3)
                except queue.Empty:
                    continue
                if not event:
                    stop("agy 没有返回完整结果，请核对 CLI 状态", "interrupted")
                name = event.get("event", "")
                body = event.get(name) or {}
                if not isinstance(body, dict):
                    continue
                if body.get("tool_info") or body.get("subagent_info"):
                    stop("拒绝本次额外工具操作", "policy")
                reported = body.get("model") or body.get("model_id")
                if isinstance(reported, str) and reported:
                    receipt["actual"] = reported
                    if reported != model:
                        stop("agy 返回的型号与请求不一致", "mismatch")
                if name != "result":
                    continue
                receipt["request"] = body.get("conversation_id")
                receipt["usage"] = {
                    k: v for k, v in (body.get("usage") or {}).items() if isinstance(v, (int, float))
                }
                if body.get("status") != "SUCCESS" or body.get("finished_reason") in (
                    "print_timeout",
                    "interrupted",
                    "error",
                ):
                    stop("agy 调用未完成，保留现场等待继续", "interrupted")
                answer = (
                    json.dumps(body["structured_output"], ensure_ascii=False)
                    if body.get("structured_output") is not None
                    else body.get("response")
                )
                if not answer:
                    stop("agy 未返回正文", "empty")
                if not receipt["actual"]:
                    stop("没有收到实际型号，本次结果不予采用", "mismatch")
                receipt["modelEvidence"] = "provider"
                return answer, receipt
        finally:
            receipt["elapsed_ms"] = int((time.monotonic() - started) * 1000)
            try:
                p.stdin.close()
                p.wait(timeout=2)
            except (OSError, subprocess.TimeoutExpired):
                p.kill()
                p.wait(timeout=3)
            read.join(2)
            p.stdout.close()

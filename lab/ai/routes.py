"""Local client registry. No model fallback. Only the two explicit CLI clients are selectable."""

import json, re, threading
from . import agy_io, codex_io
from .codex_io import ModelError
from .schema import check
from ..settings import VAR, now
from .runtime import codex_path, version
from .catalog import inspect

DEFAULT_GPT = "gpt-6.3-astra"
DEFAULT_REVIEW = "gpt-6.2-sol"
ROLES = ["plan", "review", "report", "vision"]
_lock = threading.Lock()
_registry = {}


def route(model):
    if isinstance(model, str) and not re.search(
        r"(?:^|[._-])(?:mini|nano|small|tiny|flash|lite|local)(?:[._-]|$)", model, re.I
    ):
        if re.fullmatch(r"gpt-[0-9][A-Za-z0-9._-]{0,70}", model):
            return "GPT"
        if re.fullmatch(r"gemini-(?:[0-9]|helium-)[A-Za-z0-9._-]{0,70}", model):
            return "Gemini"
    raise ModelError("只支持指定的 GPT 或 Gemini 高能力型号，不自动改用其他模型", kind="policy")


def eligible(model, family):
    try:
        return route(model) == family
    except ModelError:
        return False


def discover_agy(refresh=False):
    """Fast path returning only live Antigravity CLI Gemini models without spawning Codex."""
    with _lock:
        if _registry.get("Gemini") and not refresh and now() - _registry.get("checked_agy", 0) < 600:
            return {"Gemini": _registry["Gemini"], "checked": _registry["checked_agy"]}
        try:
            gemini = agy_io.catalogue()
            gemini["models"] = [m for m in gemini["models"] if eligible(m, "Gemini")]
            gemini["ready"] = gemini["ready"] and bool(gemini["models"])
        except Exception:
            gemini = {"ready": False, "models": [], "reason": "Failed to query agy CLI catalogue"}
        ts = now()
        _registry["Gemini"] = gemini
        _registry["checked_agy"] = ts
        return {"Gemini": gemini, "checked": ts}


def discover(refresh=False):
    with _lock:
        if _registry and not refresh and now() - _registry["checked"] < 600:
            return _registry.copy()
        codex_path.cache_clear()
        version.cache_clear()
        try:
            result, _ = inspect(codex_path())
            models = [m["id"] for m in result["models"] if eligible(m["id"], "GPT")]
            gpt = {
                "ready": bool(result["accountType"] and models),
                "models": models,
                "client": result["version"],
                "vision": [
                    m["id"]
                    for m in result["models"]
                    if m["id"] in models and "image" in (m.get("inputModalities") or [])
                ],
                "reason": "" if result["accountType"] else "请先登录当前 Codex 客户端",
            }
        except Exception:
            gpt = {
                "ready": False,
                "models": [],
                "reason": "没有读到当前桌面运行时的模型目录，未使用其他版本",
            }
        try:
            gemini = agy_io.catalogue()
            gemini["models"] = [m for m in gemini["models"] if eligible(m, "Gemini")]
            gemini["ready"] = gemini["ready"] and bool(gemini["models"])
            if gemini["ready"]:
                gemini["vision"] = agy_io.active_image_models(gemini["models"], VAR / "isolated")
        except Exception:
            gemini = {"ready": False, "models": [], "reason": "读取 agy 时中断，请在稍后刷新。"}
        _registry.update({"GPT": gpt, "Gemini": gemini, "checked": now()})
        return _registry.copy()


def call(model, prompt, schema, *, cancel=None, images=(), effort="medium", timeout=180):
    family = route(model)
    info = discover()[family]
    if not info["ready"]:
        raise ModelError(info["reason"] or "当前模型尚不可用", kind="auth")
    if model not in info["models"]:
        raise ModelError("所选版本不在当前账号目录中，保留原设置等待调整", kind="mismatch")
    if images and model not in info.get("vision", []):
        raise ModelError("此型号和入口尚未验证图片输入", kind="capability")
    engine = codex_io if family == "GPT" else agy_io
    out, receipt = engine.infer(
        model=model,
        prompt=prompt,
        schema=schema,
        cwd=VAR / "isolated",
        timeout=timeout,
        cancel=cancel,
        images=images,
        effort=effort,
    )
    if receipt.get("actual") != model or receipt.get("requested") != model:
        raise ModelError("实际型号与要求不一致，结果未采纳", kind="mismatch", receipt=receipt)
    if schema is None:
        return out, receipt
    try:
        value = check(json.loads(out), schema)
    except (TypeError, ValueError) as exc:
        raise ModelError("模型输出不满足本次结构要求，结论未采用", kind="invalid", receipt=receipt) from exc
    return value, receipt

"""Only image bytes go to the active session. No shared files or global model changes."""

from .acp import Client
from .runtime import agy_path, version
from .codex_io import ModelError
import base64, json, re, time


def infer_image(*, model, prompt, schema, cwd, timeout, cancel, images):
    c = Client(cwd, timeout, cancel)
    receipt = {"via": "agy-acp", "client": version(agy_path()), "requested": model, "images": len(images)}
    try:
        caps, s = c.start_session()
        current = s.get("models", {}).get("currentModelId")
        receipt.update(actual=current, request=s.get("sessionId"))
        if not c.can_image:
            raise ModelError("agy 当前协议不支持图片", kind="capability", receipt=receipt)
        if current != model:
            raise ModelError(
                "图片会话和所选型号不同，为保护当前客户端设置已停止", kind="mismatch", receipt=receipt
            )
        instruction = "仅根据这些图片与文字判断，不调用工具，不读取文件。只输出严格的 JSON，不要标记。不输出推理过程。"
        if schema:
            instruction += "必须遵守此结构 " + json.dumps(schema, ensure_ascii=False)
        messages = [{"type": "text", "text": instruction + "\n" + prompt}]
        for img in images:
            messages.append(
                {"type": "image", "mimeType": "image/png", "data": base64.b64encode(img).decode("ascii")}
            )
        r = c.req("session/prompt", sessionId=s["sessionId"], prompt=messages)
        usage = r.get("usage") or c.usage
        receipt.update(
            usage={k: v for k, v in usage.items() if isinstance(v, int)}, stop=r.get("stopReason")
        )
        if r.get("stopReason") != "end_turn":
            raise ModelError("图片复核未得到完成回执", kind="interrupted", receipt=receipt)
        text = "".join(c.body).strip()
        if not text:
            raise ModelError("图片复核结果为空", kind="empty", receipt=receipt)
        return re.sub(r"^(?:```json|```)\s*|\s*```$", "", text), receipt
    except ModelError as e:
        e.receipt.update(receipt)
        raise
    finally:
        receipt["elapsed_ms"] = int(1000 * (time.monotonic() - c.start))
        c.close()

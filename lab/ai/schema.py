"""Strict response schemas shared by the CLI, planner and blind reviewer."""

TEXT = {"type": "string"}
NUMBER = {"type": "integer"}
BOOL = {"type": "boolean"}


def obj(**fields):
    return {"type": "object", "properties": fields, "required": list(fields), "additionalProperties": False}


def choices(*values):
    return {"type": "string", "enum": list(values)}


def seq(child):
    return {"type": "array", "items": child}


def check(x, s, path="answer"):
    kind = s["type"]
    if kind == "object":
        if type(x) != dict or set(x) != set(s["properties"]):
            raise ValueError("字段不完整 " + path)
        for key, rule in s["properties"].items():
            check(x[key], rule, path + "." + key)
    elif kind == "array":
        if type(x) != list or len(x) > 150:
            raise ValueError("列表无效 " + path)
        for item in x:
            check(item, s["items"], path + "[]")
    elif kind == "string":
        if not isinstance(x, str) or len(x) > 16000 or ("enum" in s and x not in s["enum"]):
            raise ValueError("内容不在约定范围 " + path)
    elif kind == "integer" and type(x) != int:
        raise ValueError("数字不合法 " + path)
    elif kind == "boolean" and type(x) != bool:
        raise ValueError("判断值不合法 " + path)
    return x

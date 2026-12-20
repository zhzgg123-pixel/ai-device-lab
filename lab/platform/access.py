"""User, project and role checks. Agent credentials are never given to a browser."""

import secrets
from fastapi import HTTPException, Request
from ..settings import now, sha
from ..storage import db, one, insert, hash_password

from ..settings import PORT

COOKIE = "lab_session_" + str(PORT)


def bad(msg, status=422):
    raise HTTPException(status, msg)


def account(req: Request):
    s = req.cookies.get(COOKIE, "")
    with db() as c:
        user = one(
            c,
            """SELECT u.id,u.name,u.role FROM users u JOIN sessions s ON s.user=u.id
            WHERE s.id=? AND s.expires>? AND u.active=1""",
            (sha(s.encode()), now()),
        )
        if not user:
            bad("请先使用本机启动入口，或使用自己的账号登录。", 401)
        return user


def role(user, admin=False):
    if user["role"] == "viewer" or (admin and user["role"] != "admin"):
        bad("当前账号没有此操作权限", 403)


def project(c, user, pid):
    sql = "SELECT * FROM projects WHERE id=?"
    args = [pid]
    if user["role"] != "admin":
        sql += " AND (owner=? OR id IN (SELECT project FROM grants WHERE user=?))"
        args.extend((user["id"], user["id"]))
    value = one(c, sql, args)
    if not value:
        bad("项目不存在或无权访问", 404)
    return value


def access(c, user, tid):
    t = one(c, "SELECT * FROM tasks WHERE id=?", (tid,))
    if not t:
        bad("未找到任务", 404)
    project(c, user, t["project"])
    return t


def issue_ticket():
    token = secrets.token_urlsafe(34)
    with db(True) as c:
        c.execute("DELETE FROM tickets WHERE expires<?", (now(),))
        insert(c, "tickets", id=sha(token.encode()), user="local", expires=now() + 100)
    return token


def sign_in(c, body, response):
    c.execute("DELETE FROM sessions WHERE expires<?", (now(),))
    if not all(isinstance(body.get(k, ""), str) for k in ("ticket", "name", "password")):
        bad("请输入有效的登录信息", 401)
    if body.get("ticket"):
        key = sha(body["ticket"].encode())
        row = one(c, "SELECT * FROM tickets WHERE id=? AND expires>?", (key, now()))
        if not row:
            bad("启动凭据已使用或已过期，请重新打开本机入口", 401)
        c.execute("DELETE FROM tickets WHERE id=?", (key,))
        u = one(c, "SELECT * FROM users WHERE id=? AND active=1", (row["user"],))
    else:
        u = one(c, "SELECT * FROM users WHERE name=? AND active=1", (body.get("name", ""),))
        if not u or not secrets.compare_digest(
            u["password_hash"],
            hash_password(str(body.get("password", ""))[:500], u["password_hash"].split(".")[0]),
        ):
            bad("账号或密码不正确", 401)
    if not u:
        bad("未找到有效账号", 401)
    token = secrets.token_urlsafe(32)
    age = 7 * 86400
    insert(c, "sessions", id=sha(token.encode()), user=u["id"], expires=now() + age)
    response.set_cookie(COOKIE, token, max_age=age, httponly=True, samesite="strict")
    return {k: u[k] for k in ["id", "name", "role"]}

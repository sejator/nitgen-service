"""Query data user & terminal dari MDB Nitgen (read-only)."""

from __future__ import annotations

import logging
from dataclasses import dataclass

from src.database import DatabaseConnection

logger = logging.getLogger(__name__)

AUTH_FLAGS = (
    (1, "Finger"),
    (2, "Card"),
    (4, "Password"),
    (8, "Iris"),
    (16, "Face"),
    (32, "Vein"),
)

TERMINAL_STATUS = {0: "Normal", 255: "Not Connected"}


def describe_authtype(value) -> str:
    try:
        v = int(value or 0)
    except (TypeError, ValueError):
        return "-"
    if v <= 0:
        return "-"
    known = 0
    names = []
    for bit, name in AUTH_FLAGS:
        if v & bit:
            names.append(name)
            known |= bit
    unknown = v & ~known
    if unknown:
        names.append("0x" + format(unknown, "x"))
    return " + ".join(names) if names else "0x" + format(v, "x")


def has_finger(value) -> bool:
    try:
        return bool(int(value or 0) & 1)
    except (TypeError, ValueError):
        return False


def strip_pin(userid) -> str:
    s = str(userid or "").strip()
    return s[:-5] if len(s) > 5 else s


def terminal_status_label(status) -> str:
    try:
        s = int(status)
    except (TypeError, ValueError):
        return "-"
    return TERMINAL_STATUS.get(s, "Status " + str(s))


@dataclass
class UserRow:
    userid: str
    pin: str
    name: str
    employee_no: str
    department: str
    description: str
    authtype: int
    authtype_label: str
    finger: bool
    group_id: str
    expdate: str


@dataclass
class TerminalRow:
    nodeid: int
    name: str
    description: str
    status: int
    status_label: str
    user_count: int


class FingerDB:
    """Akses baca ke MDB fingerprint (tidak menulis apa pun)."""

    @staticmethod
    def _connect():
        return DatabaseConnection.get_odbc_connection()

    @staticmethod
    def _close(conn):
        if conn is not None:
            try:
                conn.close()
            except Exception:
                pass

    @staticmethod
    def list_users(search: str = "", limit: int = 500, only_finger: bool = False):
        conn = None
        try:
            conn = FingerDB._connect()
            cur = conn.cursor()
            where = []
            params = []
            s = (search or "").strip()
            if s:
                where.append(
                    "(username LIKE ? OR userid LIKE ? OR employeeno LIKE ? "
                    "OR department LIKE ?)"
                )
                like = "%" + s + "%"
                params.extend([like, like, like, like])
            sql = (
                "SELECT TOP " + str(int(limit)) + " userid, username, "
                "employeeno, department, description, authtype, "
                "groupid, expdate FROM NGAC_USERINFO"
            )
            if where:
                sql += " WHERE " + " AND ".join(where)
            sql += " ORDER BY username ASC"
            cur.execute(sql, params)
            out = []
            for r in cur.fetchall():
                authtype = int(r[5] or 0)
                finger = has_finger(authtype)
                if only_finger and not finger:
                    continue
                out.append(
                    UserRow(
                        userid=str(r[0]),
                        pin=strip_pin(r[0]),
                        name=str(r[1] or "-"),
                        employee_no=str(r[2] or ""),
                        department=str(r[3] or ""),
                        description=str(r[4] or ""),
                        authtype=authtype,
                        authtype_label=describe_authtype(authtype),
                        finger=finger,
                        group_id=str(r[6] or ""),
                        expdate=str(r[7] or "")[:10],
                    )
                )
            return out
        finally:
            FingerDB._close(conn)

    @staticmethod
    def list_groups():
        """Return {groupid: groupname} dari NGAC_GROUP."""
        conn = None
        try:
            conn = FingerDB._connect()
            cur = conn.cursor()
            cur.execute("SELECT groupid, groupname FROM NGAC_GROUP")
            return {int(r[0]): str(r[1] or "-") for r in cur.fetchall() if r[0] is not None}
        finally:
            FingerDB._close(conn)

    @staticmethod
    def list_terminals():
        conn = None
        try:
            conn = FingerDB._connect()
            cur = conn.cursor()
            cur.execute(
                "SELECT nodeid, nodename, description, status "
                "FROM NGAC_TERMINAL "
                "WHERE nodename IS NOT NULL AND nodename <> '' "
                "ORDER BY nodeid ASC"
            )
            terms = cur.fetchall()
            cur.execute(
                "SELECT CLng(nodeid) AS nid, COUNT(*) AS c "
                "FROM NGAC_TERMINALUSER GROUP BY CLng(nodeid)"
            )
            counts = {int(r[0]): int(r[1]) for r in cur.fetchall()}
            out = []
            for r in terms:
                nodeid = int(r[0])
                out.append(
                    TerminalRow(
                        nodeid=nodeid,
                        name=str(r[1] or "-"),
                        description=str(r[2] or ""),
                        status=int(r[3] or 0),
                        status_label=terminal_status_label(r[3]),
                        user_count=counts.get(nodeid, 0),
                    )
                )
            return out
        finally:
            FingerDB._close(conn)

    @staticmethod
    def user_terminals(userid: str):
        conn = None
        try:
            conn = FingerDB._connect()
            cur = conn.cursor()
            cur.execute(
                "SELECT t.nodeid, t.nodename, t.description, t.status "
                "FROM (NGAC_TERMINALUSER tu "
                "LEFT JOIN NGAC_TERMINAL t "
                "ON CLng(tu.nodeid) = CLng(t.nodeid)) "
                "WHERE tu.userid = ? ORDER BY t.nodeid ASC",
                (userid,),
            )
            out = []
            for r in cur.fetchall():
                out.append(
                    (
                        int(r[0]) if r[0] is not None else 0,
                        str(r[1] or "-"),
                        str(r[2] or ""),
                        terminal_status_label(r[3]),
                    )
                )
            return out
        finally:
            FingerDB._close(conn)

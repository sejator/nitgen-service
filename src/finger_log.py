# Query log absensi dari MDB Nitgen (read-only).
import json
import logging
from dataclasses import dataclass
from datetime import datetime

from src.database import DatabaseConnection

logger = logging.getLogger('finger_log')


def _strip_pin(userid):
	s = str(userid or '').strip()
	return s[:-5] if len(s) > 5 else s


@dataclass
class LogRow:
	logindex: str
	waktu: str
	raw_userid: str
	pin: str
	nama: str
	nodeid: int
	status: int
	verifikasi: int
	workcode: int

	def to_payload(self):
		data = {
			'key': self.nodeid,
			'pin': self.pin,
			'waktu': self.waktu,
			'status': self.status,
			'verifikasi': self.verifikasi,
			'workcode': int(self.workcode or 0),
		}
		return json.dumps(data, separators=(',', ':'), sort_keys=True)


PAGE_SIZE = 500


class LogDB:
	@staticmethod
	def list_logs(start, end, pin, limit=PAGE_SIZE, ok_only=False, offset=0):
		conn = None
		try:
			conn = DatabaseConnection.get_odbc_connection()
			cur = conn.cursor()
			where = ["l.userid IS NOT NULL AND TRIM(l.userid) <> ''"]
			params = []
			if start:
				try:
					where.append('l.logtime >= ?')
					params.append(datetime.strptime(start, '%Y-%m-%d %H:%M:%S'))
				except ValueError:
					pass
			if end:
				try:
					where.append('l.logtime <= ?')
					params.append(datetime.strptime(end, '%Y-%m-%d %H:%M:%S'))
				except ValueError:
					pass
			if ok_only:
				where.append('l.authresult = 0')
			p = (pin or '').strip()
			if p:
				like_p = '%' + p + '%'
				where.append('(l.userid LIKE ? OR l.userid LIKE ? OR u.username LIKE ? OR u.employeeno LIKE ?)')
				params.extend([like_p, like_p + '_____', like_p, like_p])
			safe_offset = max(0, int(offset or 0))
			fetch_top = safe_offset + int(limit)
			sql = (
				'SELECT TOP ' + str(fetch_top) + ' '
				'l.logindex, l.logtime, l.userid, u.username, l.nodeid, '
				'l.authresult, l.authtype, l.functionno '
				'FROM NGAC_LOG l LEFT JOIN NGAC_USERINFO u ON l.userid = u.userid'
			)
			if where:
				sql += ' WHERE ' + ' AND '.join(where)
			sql += ' ORDER BY l.logtime DESC'
			cur.execute(sql, params)
			out = []
			for r in cur.fetchall()[safe_offset:]:
				raw_uid = str(r[2] or '')
				logtime = r[1]
				if hasattr(logtime, 'strftime'):
					waktu = logtime.strftime('%Y-%m-%d %H:%M:%S')
				else:
					waktu = str(logtime or '')
				out.append(LogRow(
					logindex=str(r[0] or ''),
					waktu=waktu,
					raw_userid=raw_uid,
					pin=_strip_pin(raw_uid),
					nama=str(r[3] or '-'),
					nodeid=int(r[4] or 0),
					status=int(r[5] or 0),
					verifikasi=int(r[6] or 0),
					workcode=int(r[7] or 0),
				))
			return out
		finally:
			if conn is not None:
				try:
					conn.close()
				except Exception:
					pass

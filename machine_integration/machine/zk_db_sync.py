"""Backup source for Employee Checkin: the ZKTeco software's SQL Server database (uFace_800).

Separate from fetch_logs.py (which pulls straight from the machines). Read-only on the ZK side.

site_config keys:
    zk_db_host, zk_db_port (1433), zk_db_name, zk_db_user, zk_db_password
    zk_db_backfill_days (2)  - only used on the very first run, when there is no cursor yet

The cursor is CHECKINOUT.id, not CHECKTIME: the ZK software uploads punches late (manual
download), so a time based cursor would skip them.
"""

import time

import frappe

CURSOR_KEY = "zk_db_last_id"
LOCK_KEY = "zk_db_sync_lock"
LOCK_SECONDS = 600
BATCH = 500
TIME_BUDGET = 240  # seconds; the default scheduler queue kills jobs at 300


def _connect():
	import pytds

	conf = frappe.conf
	return pytds.connect(
		conf.zk_db_host,
		conf.zk_db_name,
		conf.zk_db_user,
		conf.zk_db_password,
		port=int(conf.get("zk_db_port") or 1433),
		login_timeout=15,
		timeout=60,
		autocommit=True,
		as_dict=True,
	)


def _initial_cursor(cur):
	days = int(frappe.conf.get("zk_db_backfill_days") or 2)
	cutoff = frappe.utils.add_days(frappe.utils.now_datetime(), -days)
	cur.execute("SELECT MIN(id) AS mn FROM CHECKINOUT WHERE CHECKTIME >= %s", (cutoff,))
	mn = cur.fetchone()["mn"]
	if mn is not None:
		return int(mn) - 1
	cur.execute("SELECT MAX(id) AS mx FROM CHECKINOUT")
	mx = cur.fetchone()["mx"]
	return int(mx) if mx is not None else 0


def sync_checkins_from_zk_db(dry_run=False):
	"""Scheduler entry point (every 10 minutes). With dry_run=True nothing is written and the cursor stays."""
	if not frappe.conf.get("zk_db_host"):
		return

	cache = frappe.cache()
	if not dry_run:
		if cache.get_value(LOCK_KEY):
			return
		cache.set_value(LOCK_KEY, 1, expires_in_sec=LOCK_SECONDS)

	totals = {"new": 0, "duplicate": 0, "unknown_employee": 0, "rejected": 0, "skipped": 0}
	missing_pins = set()
	started = time.monotonic()
	last_id = None
	try:
		conn = _connect()
		cur = conn.cursor()

		cur.execute("SELECT sn, IP FROM Machines")
		device_by_sn = {r["sn"]: r["IP"] for r in cur.fetchall()}

		stored = frappe.db.get_global(CURSOR_KEY)
		last_id = int(stored) if stored else _initial_cursor(cur)

		employees = set(frappe.get_all("Employee", pluck="name"))

		while time.monotonic() - started < TIME_BUDGET:
			cur.execute(
				"SELECT TOP %d c.id, u.Badgenumber AS pin, c.CHECKTIME, c.CHECKTYPE, c.sn "
				"FROM CHECKINOUT c LEFT JOIN USERINFO u ON u.USERID = c.USERID "
				"WHERE c.id > %%s ORDER BY c.id" % BATCH,
				(last_id,),
			)
			rows = cur.fetchall()
			if not rows:
				break

			for row in rows:
				last_id = int(row["id"])
				pin = (row["pin"] or "").strip()
				log_type = {"I": "IN", "O": "OUT"}.get(row["CHECKTYPE"])
				if not pin or not log_type:
					totals["skipped"] += 1
					continue
				if pin not in employees:
					totals["unknown_employee"] += 1
					missing_pins.add(pin)
					continue

				# same punch already imported straight from the machine
				if frappe.db.exists("Employee Checkin", {"employee": pin, "time": row["CHECKTIME"]}):
					totals["duplicate"] += 1
					continue

				if dry_run:
					totals["new"] += 1
					continue

				frappe.db.savepoint("zk_db_row")
				try:
					frappe.get_doc(
						{
							"doctype": "Employee Checkin",
							"employee": pin,
							"time": row["CHECKTIME"],
							"log_type": log_type,
							"device_id": device_by_sn.get(row["sn"]) or row["sn"],
						}
					).insert(ignore_permissions=True)
					totals["new"] += 1
				except Exception:
					frappe.db.rollback(save_point="zk_db_row")
					totals["rejected"] += 1
					frappe.log_error(title=f"ZK DB sync: checkin rejected (pin {pin}, id {last_id})")

			if not dry_run:
				frappe.db.set_global(CURSOR_KEY, str(last_id))
				frappe.db.commit()  # nosemgrep

		conn.close()
	except Exception:
		# the cursor only moves together with a commit, so the unfinished batch is retried next run
		frappe.db.rollback()
		frappe.log_error(title="ZK DB sync failed")
	finally:
		if not dry_run:
			cache.delete_value(LOCK_KEY)

	if missing_pins and not dry_run:
		frappe.log_error(
			title="ZK DB sync: PINs with no Employee",
			message=", ".join(sorted(missing_pins)[:100]),
		)

	return {"last_id": last_id, **totals}


@frappe.whitelist()
def sync_now(dry_run=0):
	frappe.only_for("System Manager")
	return sync_checkins_from_zk_db(dry_run=bool(int(dry_run)))

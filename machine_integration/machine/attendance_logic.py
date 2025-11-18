import frappe
from frappe.utils import get_datetime, get_time, time_diff_in_hours

def assign_shift_based_on_checkin(doc, method):
    """
    Auto-detect shift for 'Helper' employees, allowing early/late margins.
    """
    employee = frappe.get_doc("Employee", doc.employee)

    # Only for helpers
    if not employee.designation or "helper" not in employee.designation.lower():
        return

    checkin_time = get_datetime(doc.time)
    t = checkin_time.time()

    # Define time windows with buffer
    shift_a_start = get_time("06:30:00")   # 30 min early
    shift_a_end   = get_time("19:30:00")   # 30 min late

    # Detect which shift this belongs to
    if shift_a_start <= t < shift_a_end:
        shift_name = "Shift A"
    else:
        shift_name = "Shift B"

    attendance_date = checkin_time.date()
    attendance_name = frappe.db.exists("Attendance", {
        "employee": doc.employee,
        "attendance_date": attendance_date
    })

    if attendance_name:
        att = frappe.get_doc("Attendance", attendance_name)
    else:
        att = frappe.new_doc("Attendance")
        att.employee = doc.employee
        att.attendance_date = attendance_date
        att.status = "Present"

    att.shift = shift_name

    # Optional overtime logic (when both in/out exist)
    if getattr(att, "in_time", None) and getattr(att, "out_time", None):
        hours = time_diff_in_hours(att.out_time, att.in_time)
        if hours > 8:
            att.overtime_hours = hours - 8

    att.save(ignore_permissions=True)
    frappe.db.commit()

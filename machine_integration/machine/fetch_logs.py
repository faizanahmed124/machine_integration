import frappe
from zk import ZK
from datetime import datetime, date, timedelta

@frappe.whitelist()
def fetch_data():
    """Fetch attendance logs from all active biometric devices"""
    devices = frappe.get_all("Biometric Device", 
        filters={"is_active": 1}, 
        fields=["name", "device_ip", "port", "log_type"]
    )

    print(f"📋 Found {len(devices)} active biometric devices")

    for dev in devices:
        ip = dev.device_ip
        port = dev.port
        device_log_type = dev.log_type or "IN"
        
        # Skip if IP or port is None
        if not ip or ip == "None":
            print(f"❌ Skipping device '{dev.name}' with invalid IP: {ip}")
            continue
            
        if not port:
            print(f"❌ Skipping device '{dev.name}' with invalid port: {port}")
            continue

        try:
            zk = ZK(ip, port=int(port), timeout=5)
            conn = zk.connect()
            print(f"🔌 Connected to {dev.name} ({ip}:{port}) - {device_log_type} Device")

            attendances = conn.get_attendance()
            print(f"📊 Found {len(attendances)} attendance records")
            
            success_count = 0
            duplicate_count = 0
            error_count = 0

            for att in attendances:
                try:
                    employee = str(att.user_id) if att.user_id else None
                    timestamp = att.timestamp

                    # Skip if essential data is missing
                    if not employee or not timestamp:
                        error_count += 1
                        continue

                    # Use the device's log_type from Biometric Device doctype
                    log_type = device_log_type
                    
                    # Check for existing checkin to avoid duplicates
                    existing_checkin = frappe.db.exists("Employee Checkin", {
                        "employee": employee,
                        "time": timestamp,
                        "log_type": log_type
                    })

                    if existing_checkin:
                        duplicate_count += 1
                        continue

                    # Insert into Employee Checkin
                    checkin_doc = frappe.get_doc({
                        "doctype": "Employee Checkin",
                        "employee": employee,
                        "time": timestamp,
                        "log_type": log_type
                    })
                    checkin_doc.insert(ignore_permissions=True)
                    success_count += 1

                except frappe.DuplicateEntryError:
                    duplicate_count += 1
                except Exception as e:
                    error_count += 1
                    print(f"⚠️ Error processing attendance record: {e}")

            conn.disconnect()
            frappe.db.commit()
            print(f"✅ Synced {dev.name}: {success_count} new ({device_log_type}), {duplicate_count} duplicates, {error_count} errors")

        except Exception as e:
            print(f"❌ Failed to connect {dev.name} ({ip}:{port}) — {str(e)}")

    print(f"\n🎯 Sync completed for {len(devices)} devices")

@frappe.whitelist()
def import_all_checkins_again():
    """Import ALL checkins from biometric devices (fresh import)"""
    devices = frappe.get_all("Biometric Device", 
        filters={"is_active": 1}, 
        fields=["name", "device_ip", "port", "log_type"]
    )

    print(f"🔄 Starting fresh import from {len(devices)} biometric devices...")

    total_checkins = 0
    total_duplicates = 0

    for dev in devices:
        ip = dev.device_ip
        port = dev.port
        device_log_type = dev.log_type or "IN"
        
        if not ip or ip == "None":
            print(f"❌ Skipping device '{dev.name}' with invalid IP: {ip}")
            continue
            
        if not port:
            print(f"❌ Skipping device '{dev.name}' with invalid port: {port}")
            continue

        try:
            zk = ZK(ip, port=int(port), timeout=10)
            conn = zk.connect()
            print(f"🔌 Connected to {dev.name} ({ip}:{port}) - {device_log_type} Device")

            attendances = conn.get_attendance()
            print(f"📊 Found {len(attendances)} records on device")

            device_checkins = 0
            device_duplicates = 0

            for att in attendances:
                try:
                    employee = str(att.user_id) if att.user_id else None
                    timestamp = att.timestamp

                    # Skip if essential data is missing
                    if not employee or not timestamp:
                        continue

                    # Check for existing checkin to avoid duplicates
                    existing_checkin = frappe.db.exists("Employee Checkin", {
                        "employee": employee,
                        "time": timestamp,
                        "log_type": device_log_type
                    })

                    if existing_checkin:
                        device_duplicates += 1
                        total_duplicates += 1
                        continue

                    # Insert into Employee Checkin
                    checkin_doc = frappe.get_doc({
                        "doctype": "Employee Checkin",
                        "employee": employee,
                        "time": timestamp,
                        "log_type": device_log_type,
                        "device_id": dev.name
                    })
                    checkin_doc.insert(ignore_permissions=True)
                    device_checkins += 1
                    total_checkins += 1

                except frappe.DuplicateEntryError:
                    device_duplicates += 1
                    total_duplicates += 1
                except Exception as e:
                    print(f"⚠️ Error processing record: {e}")

            conn.disconnect()
            frappe.db.commit()
            
            print(f"✅ {dev.name}: {device_checkins} new, {device_duplicates} duplicates")

        except Exception as e:
            print(f"❌ Failed to connect {dev.name} ({ip}:{port}) — {str(e)}")

    print(f"\n🎯 Import completed: {total_checkins} new checkins, {total_duplicates} duplicates")
    return {
        "new_checkins": total_checkins,
        "duplicates": total_duplicates
    }

def calculate_work_hours(in_time, out_time):
    """Calculate work hours between IN and OUT time"""
    if not out_time:
        return 0
    
    time_difference = out_time - in_time
    work_hours = time_difference.total_seconds() / 3600  # Convert to hours
    return work_hours

def determine_attendance_status(in_time, out_time):
    """Determine status based on actual work hours"""
    if not out_time:
        return "Half Day"  # Only IN punch, no OUT punch
    
    work_hours = calculate_work_hours(in_time, out_time)
    
    if work_hours >= 8:
        return "Present"
    elif work_hours >= 4:
        return "Half Day"
    else:
        return "Half Day"  # Less than 4 hours

@frappe.whitelist()
def mark_attendance_for_specific_date(attendance_date):
    """Mark attendance for a specific date with work hour calculation"""
    try:
        if isinstance(attendance_date, str):
            attendance_date = datetime.strptime(attendance_date, "%Y-%m-%d").date()
        
        print(f"📅 Processing attendance for {attendance_date}...")
        
        # Get all employees with checkins on this date
        employees_data = frappe.db.sql("""
            SELECT DISTINCT ec.employee
            FROM `tabEmployee Checkin` ec
            WHERE DATE(ec.time) = %s
        """, (attendance_date,), as_dict=True)

        attendance_count = 0
        
        for employee_data in employees_data:
            employee = employee_data.employee
            
            # Get all checkins for this date
            checkins = frappe.get_all("Employee Checkin",
                filters={
                    "employee": employee,
                    "time": ["between", [f"{attendance_date} 00:00:00", f"{attendance_date} 23:59:59"]]
                },
                fields=["name", "time", "log_type"],
                order_by="time asc"
            )

            if not checkins:
                continue

            # Process checkins to find IN and OUT times
            in_time = None
            out_time = None
            
            for checkin in checkins:
                if checkin.log_type == "IN" and not in_time:
                    in_time = checkin.time
                #Accept Out ot off-shift as Out 
                if checkin.log_type == "OUT" or checkin.statud == "Off-Shift":
                    out_time = checkin.time

            # Skip if no IN time found (only OUT punches)
            if not in_time:
                print(f"⚠️  Employee {employee} has only OUT punches on {attendance_date}")
                continue

            # Determine status based on work hours
            status = determine_attendance_status(in_time, out_time)
            
            work_hours = calculate_work_hours(in_time, out_time)

            # Check if attendance already exists
            existing = frappe.db.exists("Attendance", {
                "employee": employee, 
                "attendance_date": attendance_date
            })
            
            if not existing:
                # Create new attendance
                att = frappe.new_doc("Attendance")
                att.employee = employee
                att.attendance_date = attendance_date
                att.in_time = in_time
                att.out_time = out_time
                att.status = status
                att.insert(ignore_permissions=True)
                attendance_count += 1
                print(f"✅ {employee}: {status} ({work_hours:.1f} hours) - {in_time.strftime('%H:%M')} to {out_time.strftime('%H:%M') if out_time else 'No OUT'}")

        frappe.db.commit()
        print(f"✅ {attendance_date}: {attendance_count} attendance records created")
        return attendance_count
        
    except Exception as e:
        print(f"❌ Error processing {attendance_date}: {str(e)}")
        return 0

@frappe.whitelist()
def mark_attendance_from_all_checkins():
    """Mark attendance for ALL dates with checkins"""
    try:
        print("📅 Marking attendance for ALL dates with checkins...")
        
        # Get all distinct dates that have checkins
        dates_with_checkins = frappe.db.sql("""
            SELECT DISTINCT DATE(time) as attendance_date 
            FROM `tabEmployee Checkin` 
            ORDER BY attendance_date
        """, as_dict=True)
        
        total_attendance_count = 0
        
        for date_data in dates_with_checkins:
            attendance_date = date_data.attendance_date
            date_count = mark_attendance_for_specific_date(attendance_date)
            total_attendance_count += date_count
        
        print(f"🎯 Total attendance records created: {total_attendance_count}")
        return f"✅ Created {total_attendance_count} attendance records across {len(dates_with_checkins)} dates"
        
    except Exception as e:
        print(f"❌ Failed to mark attendance: {str(e)}")
        return f"❌ Error: {str(e)}"

@frappe.whitelist()
def complete_import_and_attendance():
    """Complete process: Import all checkins + Mark attendance for all dates"""
    print("🔄 Starting complete process: Import checkins + Mark attendance...")
    
    # Step 1: Import all checkins
    print("📥 STEP 1: Importing checkins from all devices...")
    import_result = import_all_checkins_again()
    
    # Step 2: Mark attendance for all dates
    print("📅 STEP 2: Marking attendance from imported checkins...")
    attendance_result = mark_attendance_from_all_checkins()
    
    print("✅ Complete process finished!")
    return {
        "import_result": import_result,
        "attendance_result": attendance_result
    }

@frappe.whitelist()
def mark_attendance_for_previous_day():
    """Mark attendance for previous day"""
    previous_day = (datetime.now() - timedelta(days=1)).strftime('%Y-%m-%d')
    
    try:
        print(f"📅 Marking attendance for {previous_day}...")
        
        result = mark_attendance_for_specific_date(previous_day)
        
        print(f"✅ Attendance marked for {previous_day}: {result} records")
        return f"✅ Created {result} attendance records for {previous_day}"
        
    except Exception as e:
        print(f"❌ Failed to mark attendance: {str(e)}")
        return f"❌ Error: {str(e)}"

# TEST FUNCTION - Run this first to verify import is working
@frappe.whitelist()
def test_import_only():
    """Test function to only import checkins without marking attendance"""
    print("🧪 TEST: Importing checkins only...")
    result = import_all_checkins_again()
    print("🧪 Import test completed!")
    return result
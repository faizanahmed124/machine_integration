# fix_device_ips.py
import frappe

def fix_all_device_ips():
    """Fix all biometric device IP addresses by copying name to device_ip"""
    devices = frappe.get_all("Biometric Device", fields=["name"])
    
    updated_count = 0
    for device in devices:
        try:
            # Set device_ip to the device name (which is the IP address)
            frappe.db.set_value("Biometric Device", device.name, "device_ip", device.name)
            updated_count += 1
            print(f"✅ Updated {device.name}")
        except Exception as e:
            print(f"❌ Failed to update {device.name}: {e}")
    
    frappe.db.commit()
    print(f"🎯 Successfully updated {updated_count} devices")

if __name__ == "__main__":
    fix_all_device_ips()
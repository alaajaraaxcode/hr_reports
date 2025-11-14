# Copyright (c) 2025, XCODE and contributors
# For license information, please see license.txt

# import frappe


from datetime import timedelta

import frappe
from frappe import _
from frappe.utils import cint, flt, format_datetime, format_duration


def execute(filters=None):
	filters = frappe._dict(filters or {})
	columns = get_columns()
	data = get_data(filters)
	chart = get_chart_data(data)
	report_summary = get_report_summary(data)
	return columns, data, None, chart, report_summary


def get_columns():
	return [
		{"label": _("Employee"), "fieldname": "employee", "fieldtype": "Link", "options": "Employee", "width": 220},
		{"fieldname": "employee_name", "fieldtype": "Data", "label": _("Employee Name"), "width": 0, "hidden": 1},
		{"label": _("Shift"), "fieldname": "shift", "fieldtype": "Link", "options": "Shift Type", "width": 120},
		{"label": _("Attendance Date"), "fieldname": "attendance_date", "fieldtype": "Date", "width": 130},
		{"label": _("Status"), "fieldname": "status", "fieldtype": "Data", "width": 100},
		{"label": _("Shift Start Time"), "fieldname": "shift_start", "fieldtype": "Data", "width": 125},
		{"label": _("Shift End Time"), "fieldname": "shift_end", "fieldtype": "Data", "width": 125},
		{"label": _("In Time"), "fieldname": "in_time", "fieldtype": "Data", "width": 120},
		{"label": _("Out Time"), "fieldname": "out_time", "fieldtype": "Data", "width": 120},
		{"label": _("Total Working Hours"), "fieldname": "working_hours", "fieldtype": "Data", "width": 120},
		{"label": _("Late Entry By"), "fieldname": "late_entry_hrs", "fieldtype": "Data", "width": 120},
		{"label": _("Early Exit By"), "fieldname": "early_exit_hrs", "fieldtype": "Data", "width": 120},
		{"label": _("Department"), "fieldname": "department", "fieldtype": "Link", "options": "Department", "width": 150},
		{"label": _("Company"), "fieldname": "company", "fieldtype": "Link", "options": "Company", "width": 150},
		{"label": _("Shift Actual Start Time"), "fieldname": "shift_actual_start", "fieldtype": "Data", "width": 165},
		{"label": _("Shift Actual End Time"), "fieldname": "shift_actual_end", "fieldtype": "Data", "width": 165},
		{"label": _("Attendance ID"), "fieldname": "name", "fieldtype": "Link", "options": "Attendance", "width": 150},
	]


def get_data(filters):
	query = get_query(filters)
	data = query.run(as_dict=True)
	data = update_data(data, filters)
	return data


def get_report_summary(data):
	if not data:
		return None

	present_records = half_day_records = absent_records = late_entries = early_exits = 0

	for entry in data:
		if entry.status == "Present":
			present_records += 1
		elif entry.status == "Half Day":
			half_day_records += 1
		else:
			absent_records += 1

		if entry.late_entry:
			late_entries += 1
		if entry.early_exit:
			early_exits += 1

	return [
		{"value": present_records, "indicator": "Green", "label": _("Present Records"), "datatype": "Int"},
		{"value": half_day_records, "indicator": "Blue", "label": _("Half Day Records"), "datatype": "Int"},
		{"value": absent_records, "indicator": "Red", "label": _("Absent/Other Records"), "datatype": "Int"},
		{"value": late_entries, "indicator": "Red", "label": _("Late Entries"), "datatype": "Int"},
		{"value": early_exits, "indicator": "Red", "label": _("Early Exits"), "datatype": "Int"},
	]


def get_chart_data(data):
	if not data:
		return None

	total_shift_records = {}
	for entry in data:
		key = entry.shift or _("(No Shift)")
		total_shift_records.setdefault(key, 0)
		total_shift_records[key] += 1

	labels = [_(d) for d in list(total_shift_records)]
	chart = {
		"data": {"labels": labels, "datasets": [{"name": _("Shift"), "values": list(total_shift_records.values())}]},
		"type": "percentage",
	}
	return chart


def get_query(filters):
	attendance = frappe.qb.DocType("Attendance")
	checkin = frappe.qb.DocType("Employee Checkin")
	shift_type = frappe.qb.DocType("Shift Type")

	# Use LEFT JOINs so Attendance without Checkins (Absent/On Leave/etc.) are included
	query = (
		frappe.qb.from_(attendance)
		.left_join(checkin)
		.on(checkin.attendance == attendance.name)
		.left_join(shift_type)
		.on(attendance.shift == shift_type.name)
		.select(
			attendance.name,
			attendance.employee,
			attendance.employee_name,
			attendance.shift,
			attendance.attendance_date,
			attendance.status,
			attendance.in_time,
			attendance.out_time,
			attendance.working_hours,
			attendance.late_entry,
			attendance.early_exit,
			attendance.department,
			attendance.company,
			checkin.shift_start,
			checkin.shift_end,
			checkin.shift_actual_start,
			checkin.shift_actual_end,
			shift_type.enable_late_entry_marking,
			shift_type.late_entry_grace_period,
			shift_type.enable_early_exit_marking,
			shift_type.early_exit_grace_period,
		)
		.where(attendance.docstatus == 1)
		.groupby(attendance.name)
	)

	# Apply filters safely
	if filters.get("from_date"):
		query = query.where(attendance.attendance_date >= filters.from_date)
	if filters.get("to_date"):
		query = query.where(attendance.attendance_date <= filters.to_date)

	# respect consider_grace_period in SQL filters only when explicitly asked
	consider_grace = cint(filters.get("consider_grace_period")) == 1

	# Late/Early SQL-side filters only if not considering grace period
	if filters.get("late_entry") and not consider_grace:
		# Only rows with both in_time and shift_start should be considered
		query = query.where((attendance.in_time.isnotnull()) & (checkin.shift_start.isnotnull()) & (attendance.in_time > checkin.shift_start))

	if filters.get("early_exit") and not consider_grace:
		query = query.where((attendance.out_time.isnotnull()) & (checkin.shift_end.isnotnull()) & (attendance.out_time < checkin.shift_end))

	# Generic equality filters (employee, company, department, status, shift, etc.)
	for key, val in filters.items():
		if key in {"from_date", "to_date", "consider_grace_period", "late_entry", "early_exit"}:
			continue
		if hasattr(attendance, key):
			query = query.where(getattr(attendance, key) == val)

	return query


def update_data(data, filters):
	consider_grace = cint(filters.get("consider_grace_period")) == 1
	for d in data:
		update_late_entry(d, consider_grace)
		update_early_exit(d, consider_grace)

		d.working_hours = format_hours_to_hhmm(d.working_hours)
		d.in_time, d.out_time = format_in_out_time(d.in_time, d.out_time, d.attendance_date)
		d.shift_start, d.shift_end = convert_datetime_to_time_for_same_date(d.shift_start, d.shift_end)
		d.shift_actual_start, d.shift_actual_end = convert_datetime_to_time_for_same_date(
			d.shift_actual_start, d.shift_actual_end
		)
	return data


def format_float_precision(value):
	precision = cint(frappe.db.get_default("float_precision")) or 2
	return flt(value, precision)


def format_hours_to_hhmm(hours):
	"""Convert decimal hours to hh:mm format"""
	if not hours:
		return "00:00"
	hours = flt(hours)
	hours_int = int(hours)
	minutes = int((hours - hours_int) * 60)
	return f"{hours_int:02d}:{minutes:02d}"


def format_in_out_time(in_time, out_time, attendance_date):
	if in_time and not out_time and in_time.date() == attendance_date:
		in_time = in_time.time()
	elif out_time and not in_time and out_time.date() == attendance_date:
		out_time = out_time.time()
	else:
		in_time, out_time = convert_datetime_to_time_for_same_date(in_time, out_time)
	return in_time, out_time


def convert_datetime_to_time_for_same_date(start, end):
	if start and end and start.date() == end.date():
		start = start.time()
		end = end.time()
	else:
		start = format_datetime(start) if start else None
		end = format_datetime(end) if end else None
	return start, end


def update_late_entry(entry, consider_grace_period):
	# Guard against None values from LEFT JOIN
	if not entry.in_time or not entry.shift_start:
		entry.late_entry_hrs = None
		return

	if consider_grace_period:
		if entry.late_entry:
			entry_grace_period = entry.late_entry_grace_period if entry.enable_late_entry_marking else 0
			start_time = entry.shift_start + timedelta(minutes=entry_grace_period)
			if entry.in_time > start_time:
				entry.late_entry_hrs = entry.in_time - start_time
			else:
				entry.late_entry_hrs = None
	else:
		if entry.in_time > entry.shift_start:
			entry.late_entry = 1
			entry.late_entry_hrs = entry.in_time - entry.shift_start
		else:
			entry.late_entry_hrs = None

	if entry.late_entry_hrs:
		entry.late_entry_hrs = format_duration(entry.late_entry_hrs.total_seconds())


def update_early_exit(entry, consider_grace_period):
	# Guard against None values from LEFT JOIN
	if not entry.out_time or not entry.shift_end:
		entry.early_exit_hrs = None
		return

	if consider_grace_period:
		if entry.early_exit:
			exit_grace_period = entry.early_exit_grace_period if entry.enable_early_exit_marking else 0
			end_time = entry.shift_end - timedelta(minutes=exit_grace_period)
			if entry.out_time < end_time:
				entry.early_exit_hrs = end_time - entry.out_time
			else:
				entry.early_exit_hrs = None
	else:
		if entry.out_time < entry.shift_end:
			entry.early_exit = 1
			entry.early_exit_hrs = entry.shift_end - entry.out_time
		else:
			entry.early_exit_hrs = None

	if entry.early_exit_hrs:
		entry.early_exit_hrs = format_duration(entry.early_exit_hrs.total_seconds())

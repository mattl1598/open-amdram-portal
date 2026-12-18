import re
from datetime import datetime

from flask import Request


def request_to_json(req: Request):
	data = {
		"method": req.method,
		"path": req.path,
		"json": req.json,
		"form": req.form.to_dict(),
		"args": req.args.to_dict(),
		"content_type": req.content_type,
		"endpoint": req.endpoint,
		"origin": req.referrer,
	}

	return data


def datetime_formatter(date):
	dt = datetime.fromisoformat(date) if isinstance(date, str) else date

	day = ["Mon", "Tues", "Weds", "Thurs", "Fri", "Sat", "Sun"][dt.weekday()]
	month = ["Jan", "Feb", "Mar", "Apr", "May", "Jun",
				"Jul", "Aug", "Sep", "Oct", "Nov", "Dec"][dt.month - 1]

	def ord_suffix(n):
		if 10 < n % 100 < 21:
			return "th"
		return {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")

	ampm = "pm" if dt.hour >= 12 else "am"
	hour = dt.hour % 12 or 12

	return f"{day} {dt.day}{ord_suffix(dt.day)} {month} {hour}:{dt.minute}{ampm}"


def extract_numbers(string):
	# Use regular expression to find all numbers in the string
	numbers = re.findall(r'\d+', string)
	# Convert the first number found to an integer (assuming there's at least one number)
	return "".join(numbers) if numbers else float('inf')


import json
import re
from pprint import pprint

from flask import Blueprint, make_response, redirect, render_template, request, session, abort, jsonify, url_for
from flask_login import current_user, login_required
from datetime import timedelta, datetime

from jinja2.lexer import TOKEN_DOT
from sqlalchemy import case, func, or_, select, text
from webapp.models import *
from flask import current_app as app

from webapp.react_email_routes import send_email
from webapp.react_permissions import check_page_permission
from webapp.tickets_routes import collect_orders, get_ticket_types, OrderInfo
from webapp.react_store_routes import datetime_formatter

bp = Blueprint("react_tickets_routes", __name__)


def extract_numbers(string):
	# Use regular expression to find all numbers in the string
	numbers = re.findall(r'\d+', string)
	# Convert the first number found to an integer (assuming there's at least one number)
	return "".join(numbers) if numbers else float('inf')


@bp.get("/members/bookings")
def bookings():
	check_page_permission("bookings")
	now = datetime.utcnow()
	show = Show.query.filter(Show.date < now).order_by(Show.date.desc()).first()
	end_of_last_show = show.date + timedelta(days=1)
	next_show = Show.query.filter(Show.date > now).order_by(Show.date.asc()).first()

	mods = db.session.query(
		func.coalesce(func.json_agg(
			func.json_build_object(
				"id", BookingModifications.id,
				"ref", BookingModifications.ref_num,
				"from_item", BookingModifications.from_item,
				"change_quantity", BookingModifications.change_quantity,
				"to_item", BookingModifications.to_item,
				"is_reservation", BookingModifications.is_reservation,
				"mark_as_paid", BookingModifications.mark_as_paid,
				"note", BookingModifications.note,
			)
		), '[]')
	).filter(BookingModifications.datetime > end_of_last_show).scalar()

	items = []

	for perf in db.session.query(Performance).filter(Performance.date > end_of_last_show).join(Show, Performance.show_id == Show.id).all():
		items.append(f"{perf.show.title} - {datetime_formatter(perf.date)} - Adult")
		items.append(f"{perf.show.title} - {datetime_formatter(perf.date)} - Child")

	items = sorted(items, key=extract_numbers)

	performances = db.session.query(
		func.coalesce(func.json_agg(
			func.json_build_object(
				"id", text("results.id"),
				"date", text("results.date"),
				"layout", text("results.layout"),
				"seat_assignments", text("results.seat_assignments")
			)
		), '[]')
	).select_from(
		db.session.query(
			Performance.id.label("id"),
			Performance.date.label("date"),
			Performance.layout.label("layout"),
			Performance.seat_assignments.label("seat_assignments"),
		).order_by(
			Performance.date.asc()
		).filter(
			Performance.show_id == next_show.id
		).subquery().alias("results")
	).scalar()

	past_shows = db.session.query(
		func.coalesce(func.json_agg(
			func.json_build_object(
				"id", text("results.id"),
				"title", text("results.title"),
				"date", text("results.date")
			)
		), '[]')
	).select_from(db.session.query(
		Show.id, Show.title, Show.date
	).order_by(Show.date.desc()).subquery().alias("results")).scalar()

	# performances = Performance.query.filter(Performance.date > end_of_last_show).order_by(Performance.date.asc()).all()
	data = {
		"type": "bookings",
		"title": "Manage Bookings",
		"mods": mods,
		"performances": performances,
		"items": items,
		"past_shows": past_shows
	}

	if "react" in request.args.keys():
		return jsonify(data)
	else:
		data["initialData"] = True
		return render_template(
			"react_template.html",
			data=data
		)


@bp.post("/members/api/bookings/send_new_receipt")
def send_new_receipt():
	email = request.json.get("email")
	show_id = request.json.get("show_id")
	ref = request.json.get("ref")
	if not email:
		return {
			"code": 400,
			"msg": "Email is required."
		}
	elif not show_id:
		return {
			"code": 400,
			"msg": "Show ID is required."
		}
	elif not ref and ref != 0:
		return {
			"code": 400,
			"msg": "Reference is required."
		}

	body = receipt(show_id, ref)

	send_email(
		body,
		subject="Order Confirmation - Silchester Players",
		to=email,
		email_from=app.envs.box_office_email,
		bcc=[app.envs.box_office_email]
	)

	return {
		"code": 200,
		"msg": "Email sent successfully."
	}


@bp.post("/members/api/bookings/add_new_performance")
def add_new_performance():
	check_page_permission("bookings")
	next_show = db.session.query(
		Show.id
	).filter(
		Show.date > datetime.utcnow()
	).order_by(Show.date.asc()).limit(1).scalar()

	date_string = request.form.get("datetime")
	if date_string is None:
		return {
			"code": 400,
			"msg": "Invalid date."
		}

	date_from_form = datetime.strptime(date_string, "%Y-%m-%dT%H:%M")

	exists = bool(db.session.query(
		Performance.id
	).filter(
		Performance.date == date_from_form
	).limit(1).scalar())

	if exists:
		return {
			"code": 400,
			"msg": "Performance at that time already exists."
		}

	new_perf = Performance(
		id=Performance.get_new_id(),
		show_id=next_show,
		date=request.form.get("datetime"),
		layout={"rowCount": 1, "hiddenSeats": [], "newSeats": 0, "fullWidth": 12},
		seat_assignments={}
	)
	db.session.add(new_perf)
	db.session.commit()

	return {
		"code": 200,
		"msg": "Successfully added new performance"
	}


@bp.route("/members/api/bookings/add_booking_mod", methods=["POST"])
def add_booking_mod():
	new_mod = BookingModifications(
		id=BookingModifications.get_new_id(),
		datetime=datetime.utcnow(),
		ref_num=int(request.form.get("ref_num")),
		from_item=request.form.get("from_item"),
		change_quantity=int(request.form.get("change_quantity")),
		to_item=request.form.get("to_item"),
		is_reservation=(request.form.get("is_reservation") == 'on'),
		note=request.form.get("note")
	)
	db.session.add(new_mod)
	db.session.commit()
	return {
		"code": 200,
		"msg": "Added new booking modification"
	}


@bp.post("/members/api/bookings/delete_booking_mod")
def delete_booking_mod():
	mod_id = request.json.get("id")
	if not mod_id:
		return {
			"code": 400,
			"msg": "Booking modification ID is required."
		}

	booking_mod = db.session.query(BookingModifications).filter_by(id=mod_id).first()
	if not booking_mod:
		return {
			"code": 404,
			"msg": "Booking modification not found."
		}

	db.session.delete(booking_mod)
	db.session.commit()
	return {
		"code": 200,
		"msg": "Booking modification deleted successfully."
	}


@bp.route("/members/bookings/seating/<perf_id>", methods=["GET", "POST"])
def seating_planner(perf_id):
	check_page_permission("bookings")
	if request.method == "POST":
		performance = Performance.query.filter_by(id=perf_id).first_or_404()
		performance.layout = request.json.get("layout")
		performance.seat_assignments = request.json.get("assignments")

		db.session.commit()
		return {
			"code": 200,
			"msg": "Saved!"
		}
	else:
		data = db.session.query(
			func.json_build_object(
				"type", "seating",
				"date", Performance.date,
				"defaultRowCount", Performance.layout["rowCount"],
				"initialHiddenSeats", Performance.layout["hiddenSeats"],
				"initialAssignment", Performance.seat_assignments,
				"showName", Show.title,
				"authors", func.coalesce(Show.author, "")
			)
		).filter(
			Performance.id == perf_id
		).join(
			Show, Show.id == Performance.show_id
		).limit(1).scalar()

		if "react" in request.args.keys():
			return jsonify(data)
		else:
			data["initialData"] = True
			return render_template(
				"react_template.html",
				data=data
			)


@bp.post("/members/api/bookings/save_seating/<perf_id>")
def save_seating(perf_id):
	performance = Performance.query.filter_by(id=perf_id).first_or_404()
	performance.layout = request.json.get("layout")
	performance.seat_assignments = request.json.get("assignments")

	db.session.commit()
	return {
		"code": 200,
		"msg": "Saved."
	}


# TODO: replace name with collect_orders in all uses
def test_collect_orders(show_id="", as_tree=True):
	now = datetime.now() - timedelta(days=1)
	square_date_format = "%Y-%m-%dT%H:%M:%S.%fZ"
	if show_id == "":
		show = Show.query.filter(Show.date < now).order_by(Show.date.desc()).first()
		end_of_last_show = show.date + timedelta(days=1)
		show_id = show.id
		date_filter = {
			"created_at": {
				"start_at": end_of_last_show.strftime(square_date_format)
			}
		}
	else:
		end_of_this_show = Show.query.get(show_id).date + timedelta(days=1)
		end_of_last_show = Show.query.filter(Show.date < end_of_this_show).filter(Show.id != show_id).order_by(
			Show.date.desc()).first().date + timedelta(days=1)
		date_filter = {
			"created_at": {
				"start_at": end_of_last_show.strftime(square_date_format),
				"end_at": end_of_this_show.strftime(square_date_format),
			}
		}

	# perf_tree = get_ticket_types()
	perf_tree = {}
	location_ids = []
	if app.envs.square_environment == "production":
		location_ids = ["0W6A3GAFG53BH", "M1D6QJY6BHW9R"]
		if app.envs.square_webstore_location:
			location_ids.append(app.envs.square_webstore_location)
	else:
		location_ids = [app.envs.square_webstore_location]

	results = app.square.orders.search_orders(
		body={
			"location_ids": location_ids,
			"query": {
				"sort": {
					"sort_field": "CREATED_AT",
					"sort_order": "ASC"
				},
				"filter": {
					"date_time_filter": date_filter,
					"state_filter": {
						"states": [
							"OPEN",
							"COMPLETED"
						]
					},
					"fulfillment_filter": {
						"fulfillment_types": [
							"PICKUP"
						]
					}
				}
			}
		}
	)

	if results.is_error():
		print("Error:", results.errors)
		return {
			"code": 500,
			"msg": f"Square API Error {results.errors}"
		}

	reservations = db.session.query(
		func.coalesce(func.json_agg(func.json_build_object(
			"ticket_type", BookingModifications.to_item,
			"ticket_quantity", BookingModifications.change_quantity,
			"name", BookingModifications.from_item,
			"note", case(
					*[
						(BookingModifications.is_reservation == True, "Reserved - "),
						(BookingModifications.is_reservation == False, "Comped - ")
					]
				) + (BookingModifications.note or ""),
			"date", func.to_char(BookingModifications.datetime, 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'),
			"id", BookingModifications.id,
			"ref", BookingModifications.ref_num,
		)), '[]')
	).filter(
		BookingModifications.ref_num < 0,
		BookingModifications.datetime < date_filter["created_at"].get("end_at", datetime.utcnow()),
		BookingModifications.datetime > date_filter["created_at"].get("start_at"),
	).scalar()

	# old movements system
	# movements_subquery = select(
	# 	BookingModifications.ref_num.label("ref_num"),
	# 	func.coalesce(func.json_agg(func.json_build_object(
	# 		"from", func.json_build_object(
	# 			"ticket_type", BookingModifications.from_item,
	# 			"ticket_quantity", BookingModifications.change_quantity * -1,
	# 			"name", "",
	# 			"note", BookingModifications.note or "",
	# 			"date", func.to_char(BookingModifications.datetime, 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'),
	# 			"id", BookingModifications.id,
	# 			"ref", BookingModifications.ref_num,
	# 		),
	# 		"to", func.json_build_object(
	# 			"ticket_type", BookingModifications.to_item,
	# 			"ticket_quantity", BookingModifications.change_quantity,
	# 			"name", "",
	# 			"note", BookingModifications.note or "",
	# 			"date", func.to_char(BookingModifications.datetime, 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'),
	# 			"id", BookingModifications.id,
	# 			"ref", BookingModifications.ref_num,
	# 		)
	# 	)), '[]').label("mods")
	# ).filter(
	# 	BookingModifications.ref_num >= 0,
	# 	BookingModifications.datetime < date_filter["created_at"].get("end_at", datetime.utcnow()),
	# 	BookingModifications.datetime > date_filter["created_at"].get("start_at"),
	# 	BookingModifications.change_quantity >= 1,
	# ).group_by(BookingModifications.ref_num).subquery()

	# movements = db.session.query(
	# 	func.coalesce(func.json_object_agg(
	# 		movements_subquery.c.ref_num,
	# 		movements_subquery.c.mods
	# 	), '{}')
	# ).scalar()

	movements_subquery = select(
		BookingModifications.ref_num.label("ref_num"),
		func.coalesce(func.json_agg(
			func.json_build_object(
				"from", BookingModifications.from_item,
				"to", BookingModifications.to_item,
				"quantity", BookingModifications.change_quantity,
				"name", "",
				"note", BookingModifications.note or "",
				"date", func.to_char(BookingModifications.datetime, 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'),
				"id", BookingModifications.id,
				"ref", BookingModifications.ref_num,
			)
		), '[]').label("mods")
	).filter(
		BookingModifications.ref_num >= 0,
		BookingModifications.datetime < date_filter["created_at"].get("end_at", datetime.utcnow()),
		BookingModifications.datetime > date_filter["created_at"].get("start_at"),
		BookingModifications.change_quantity >= 1,
	).group_by(BookingModifications.ref_num).subquery()
	movements = db.session.query(
		func.coalesce(func.json_object_agg(
			movements_subquery.c.ref_num,
			movements_subquery.c.mods
		), '{}')
	).scalar()

	refunds = db.session.query(
		func.coalesce(
			func.json_agg(
				func.json_build_object(
					"ticket_type", BookingModifications.to_item,
					"ticket_quantity", BookingModifications.change_quantity,
					"name", "",
					"note", BookingModifications.note or "",
					"date", func.to_char(BookingModifications.datetime, 'YYYY-MM-DD"T"HH24:MI:SS.MS"Z"'),
					"id", BookingModifications.id,
					"ref", BookingModifications.ref_num,
				)
			)
			, '[]'
		)
	).filter(
		BookingModifications.ref_num >= 0,
		BookingModifications.change_quantity < 0,
		BookingModifications.datetime < date_filter["created_at"].get("end_at", datetime.utcnow()),
		BookingModifications.datetime > date_filter["created_at"].get("start_at"),
		or_(
			BookingModifications.from_item == BookingModifications.to_item,
			BookingModifications.from_item.is_(None),
			BookingModifications.from_item == ""
		)
	).scalar()

	items = []

	for i in range(0, len(results.body.get("orders") or [])):
		order = results.body["orders"][i]
		if order.get("tenders")[0].get("type") == "CARD" and not order.get("tenders")[0].get("card_details").get("status") == "FAILED":
			for item in order.get("line_items", []):
				if item["quantity"]:
					tickets_info = {
						"ticket_type": item["name"],
						"ticket_quantity": item["quantity"],
						"ticket_price": item["base_price_money"]["amount"],
						"name": order["fulfillments"][0]["pickup_details"]["recipient"]["display_name"],
						"email": order["fulfillments"][0]["pickup_details"]["recipient"]["email_address"],
						"note": order["fulfillments"][0]["pickup_details"].get("note"),
						"date": order["created_at"],
						"id": order["id"],
						"show_id": show_id,
						"ref": i
					}

					# For old movements system
					# order_info = OrderInfo(**tickets_info)
					# items.append(order_info)

					for move in movements.get(str(i), []):
						if move.get("from") == tickets_info["ticket_type"]:
							if move.get("note"):
								tickets_info["note"] = " - ".join({move.get("note") or "", tickets_info["note"] or ""}.difference({""}))
							if move.get("quantity") == tickets_info["ticket_quantity"]:
								tickets_info["ticket_type"] = move.get("to")
							else:
								remaining = {**tickets_info}
								remaining["ticket_quantity"] = int(remaining["ticket_quantity"]) - move.get("quantity", 0)
								tickets_info["ticket_type"] = move.get("to")
								tickets_info["ticket_quantity"] = move.get("quantity", 0)
								items.append(OrderInfo(**remaining))
							break

					items.append(OrderInfo(**tickets_info))

			# Old movements system
			# for move in movements.get(str(i), []):
			# 	order_data = {
			# 		"id": order["id"],
			# 		"name": order["fulfillments"][0]["pickup_details"]["recipient"]["display_name"],
			# 		"note": order["fulfillments"][0]["pickup_details"].get("note"),
			# 		"show_id": show_id,
			# 	}
			# 	from_info = move.get("from") | order_data
			# 	to_info = move.get("to") | order_data
			# 	to_info["note"] = " - ".join({move.get("to", {}).get("note") or "", order_data["note"] or ""}.difference({""}))
			#
			# 	items.append(OrderInfo(**from_info))
			# 	items.append(OrderInfo(**to_info))

			for refund in refunds:
				if refund.get("ref") == i:
					refund["id"] = order["id"]

	items = [
		*items,
		*[OrderInfo(**tickets_info) for tickets_info in reservations],
		*[OrderInfo(**tickets_info) for tickets_info in refunds],
	]

	if as_tree:
		# pprint(items)
		for item in items:
			keys = list(item.tickets.keys())[0].split(" - ", 2)
			if len(keys) == 3:
				item.tickets[keys[2]] = item.tickets.pop(list(item.tickets.keys())[0])
				if (existing := perf_tree.setdefault(keys[0], {}).setdefault(keys[1], {}).get(item.id)) is not None:
					perf_tree[keys[0]][keys[1]][item.id] = existing + item
				else:
					perf_tree[keys[0]][keys[1]][item.id] = item
		# pprint(perf_tree)
		return perf_tree
		# return json.loads(json.dumps(perf_tree, default=OrderInfo.default))
	else:
		orders = {}
		for item in items:
			if item.ref not in orders:
				orders[item.ref] = item
			else:
				orders[item.ref] += item

		return orders


@bp.get("/members/api/orders/<show>")
@bp.get("/members/api/orders/<show>/<perf>")
def orders_api(show, perf=None):
	"""admin"""
	if "auth" in request.args.keys():
		if request.args.get("auth") != KeyValue.query.get("api_key").value:
			abort(401)
	else:
		check_page_permission("bookings")

	show_title = show

	show_id = db.session.query(
		Show.id, Show.date
	).filter(
		Show.title == show_title
	).order_by(
		Show.date.desc()
	).first().id

	perf_tree = test_collect_orders(show_id=show_id)
	if "<" in show:
		abort(404)

	if perf is None:
		return jsonify(json.loads(json.dumps(perf_tree.get(show.replace("`", "'"), {}), default=OrderInfo.default)))

	if "<" in perf:
		abort(404)
	return jsonify(json.loads(json.dumps(list((perf_tree.get(show.replace("`", "'"), {}).get(perf) or {}).values()), default=OrderInfo.default)))


@bp.get("/members/api/orders/show_id/<show_id>")
@bp.get("/members/api/orders/show_id/<show_id>/<perf>")
def orders_by_show_id(show_id, perf=None):
	"""admin"""
	if "auth" in request.args.keys():
		if request.args.get("auth") != KeyValue.query.get("api_key").value:
			abort(401)
	else:
		check_page_permission("bookings")

	if "<" in show_id:
		abort(404)

	show = db.session.query(Show).filter(Show.id == show_id).first().title
	perf_tree = test_collect_orders(show_id=show_id)

	if perf is None:
		return jsonify(json.loads(json.dumps(perf_tree.get(show.replace("`", "'"), {}), default=OrderInfo.default)))

	if "<" in perf:
		abort(404)
	return jsonify(json.loads(json.dumps(list((perf_tree.get(show.replace("`", "'"), {}).get(perf) or {}).values()), default=OrderInfo.default)))


@bp.get("/members/bookings/receipt/<show_id>/<int:ref>")
def receipt(show_id: str, ref: int):
	check_page_permission("bookings")

	# show = db.session.query(Show.title).filter(Show.id == show_id).first()
	orders = test_collect_orders(show_id=show_id, as_tree=False)

	# pprint(orders)

	order = orders.get(ref)

	items = {}
	for ticket, ticket_details in order.tickets.items():
		if ticket_details.quantity:
			show, date, ticket_type = ticket.split(" - ")
			if date not in items.keys():
				items[date] = {
					"name": show,
					"date": date,
					# "perf_id": perf.id,
					# "perf_num": perf_num,
					# "perf_count": len(perf_ids),
					"tickets": [],
					"total": 2400
				}
			items[date]["tickets"].append({
				"type": ticket_type,
				"quantity": ticket_details,
				"price": ticket_details.price,
				"total": ticket_details.total()
			})

	total = 0

	for item in items.values():
		item["total"] = sum(ticket["total"] for ticket in item["tickets"])
		total += item["total"]

	order_details = {
		"name": order.name,
		"email": order.email,
		"note": order.note,
		"total": total,
		"date": datetime.strptime(order.date, "%Y-%m-%dT%H:%M:%S.%fZ")
	}

	return render_template("order_email_template.html", items=items, order_details=order_details)


# @bp.get("/members/bookings/preview_receipt/<order_id>")
# def preview_receipt(order_id):
# 	check_page_permission("bookings")
# 	order = Order.query.get(order_id)
# 	if order is None:
# 		return {
# 			"code": 404,
# 			"msg": "Order not found"
# 		}
# 	return render_template("order_email_template.html", order=order)


@bp.post("/members/api/bookings/historic_sales")
def historic_sales_api():
	check_page_permission("bookings")
	square_date_format = "%Y-%m-%dT%H:%M:%S.%fZ"
	show_id = request.json.get("showID")
	show = db.session.query(Show).filter(Show.id == show_id).first()
	if show is None:
		return {
			"code": 404,
			"msg": "Show not found"
		}

	perf_tree = test_collect_orders(show_id=show_id)
	ref_map = {}
	for perfs in perf_tree.values():
		for perf, orders in perfs.items():
			for order_id, details in orders.items():
				ref_map[order_id] = details.ref

	if (end_date := show.date + timedelta(days=14)) > datetime.utcnow():
		end_date = datetime.utcnow()
	start_date = Show.query.filter(Show.date < show.date).order_by(Show.date.desc()).first().date + timedelta(days=2)

	# print(end_date)
	# print(start_date.strftime("%Y-%m-%dT%H:%M:%S"))
	results = app.square.orders.search_orders(
		body={
			"location_ids": [
				"0W6A3GAFG53BH",
				"M1D6QJY6BHW9R",
				app.envs.square_webstore_location
			],
			"query": {
				"sort": {
					"sort_field": "CREATED_AT",
					"sort_order": "ASC"
				},
				"filter": {
					"date_time_filter": {
						"created_at": {
							"start_at": start_date.strftime(square_date_format),
							"end_at": end_date.strftime(square_date_format)
						}
					},
					"state_filter": {
						"states": [
							"OPEN",
							"COMPLETED"
						]
					}
				}
			}
		}
	)
	if results.is_error():
		# print("Error:", results.errors)
		return {
			"code": 500,
			"msg": "Square API error (Orders)."
		}

	sums = {}
	payment_ids = set()
	refunds = []
	at_door_orders = []
	expected_refunds = 0
	foh_payment_ids = set()

	mods_db = db.session.query(
		BookingModifications.ref_num, func.json_agg(func.json_build_object(
			"id", BookingModifications.id,
			"ref_num", BookingModifications.ref_num,
			"from_item", BookingModifications.from_item,
			"change_quantity", BookingModifications.change_quantity,
			"to_item", BookingModifications.to_item,
			"is_reservation", BookingModifications.is_reservation,
			"mark_as_paid", BookingModifications.mark_as_paid,
		))
	).filter(
		BookingModifications.datetime > start_date,
		BookingModifications.datetime < end_date,
	).group_by(BookingModifications.ref_num).all()

	foh_totals = {
		"paid": 0,
		"refunds": 0,
		"cash": 0,
		"fees": 0,
		"net": 0
	}

	test_int = 0

	mods = {}
	for mod_db in mods_db:
		mods[mod_db[0]] = mod_db[1]
	for order in results.body.get("orders", []):
		if "returned_quantities" in order.keys():
			for refund in order["returned_quantities"]:
				refunds.append((refund.get("refunded_money") or {}).get("amount"))
		if order.get("state") in ["OPEN"]:
			valid_payment = True
		else:
			valid_payment = True

		try:
			if order.get("total_money", {}).get("amount", 0) > 0 and order.get("tenders"):
				for tender in order["tenders"]:
					if not (((tender.get("card_details") or {}).get("status") == "CAPTURED") or (tender.get("type") == "CASH")):
						valid_payment = False
			else:
				valid_payment = False
		except KeyError as e:
			print("KeyError:", e)
			# pprint(order)

		if order["id"] == "a1chwKej8tL1VfdIKJyrFH4SrjUZY":
			# print("CASH???", valid_payment, test_int)
			test_int += 1
		if valid_payment:
			# print(order["id"])
			valid_order = True
			foh_order = False
			is_cash = False
			item_sums = {}
			item_refunds = []

			if order["id"] == "c6MuH4x9fOhVm5LJ8UkI90iUPCGZY":
				# bunfight age concern ticket correction
				order["line_items"][0]["name"] = "Bunfight at the OK Corral - Sat 7th Feb 2:30pm - Adult"
			for item in order["line_items"]:
				item_name = item.get("name") or ""
				if item_name and show.title.replace("`", "'") in item_name:
					if "returned_quantities" in item.keys():
						for refund in item["returned_quantities"]:
							item_refunds.append((refund.get("refunded_money") or {}).get("amount"))
					base_price = item.get("base_price_money", {}).get("amount", 0)
					item_sum = item_sums.get(item["name"], {}).get(base_price, {"amount": 0, "discounts": 0})
					item_sum["amount"] += int(item["quantity"])
					if item_sums.get(item["name"]) is None:
						item_sums[item["name"]] = {}
					if "applied_discounts" in item.keys():
						total_discount = 0
						for discount in item["applied_discounts"]:
							total_discount += discount.get("applied_money", {}).get("amount", 0)
						item_sum["discounts"] += total_discount
					item_sums[item["name"]][base_price] = item_sum
				elif "Membership" not in item_name and order.get("location_id"):
					foh_order = True
					valid_order = False
				else:
					valid_order = False

			if valid_order:
				for tender in order["tenders"]:
					payment_ids.add(tender["id"])
				order_ref = ref_map.get(order.get("id"))
				if order_ref is None:
					at_door_orders.append(order)
				else:
					if (mod_list := mods.get(order_ref)) is not None:
						for mod in mod_list:
							# if mod.to_item and mod.from_item and mod.from_item != mod.to_item:
							# 		if mod.from_item.split(" - ", 2)[-1] == "Adult" and mod.to_item.split(" - ", 2)[-1] == "Junior":
							# 			# change from adult to junior with partial refund
							# 			from_value = {"Adult": 1200, "Junior": 1000, "Free": 0}.get(
							# 				mod.from_item.split(" - ")[-1]) * mod.change_quantity
							# 			to_value = {"Adult": 1200, "Junior": 1000, "Free": 0}.get(
							# 				mod.to_item.split(" - ")[-1]) * mod.change_quantity
							# 			expected_refunds += from_value - to_value
							if mod.get("ref_num") >= 0 and mod.get("from_item") and mod.get("change_quantity") > 0:
								# change performance
								price, from_dict = list(item_sums[mod.get("from_item")].items())[0]

								move_me = {
									"amount": mod.get("change_quantity"),
									"discounts": from_dict.get("discounts") * mod.get("change_quantity")/from_dict.get("amount")
								}
								for k, v in move_me.items():
									item_sums[mod.get("from_item")][price][k] = from_dict[k] - v
									item_sums[mod.get("to_item")] = item_sums.get(mod.get("to_item"), {})
									item_sums[mod.get("to_item")][price] = item_sums[mod.get("to_item")].get(price, {})
									item_sums[mod.get("to_item")].get(price, {})[k] = v + item_sums.get(mod.get("to_item"), {}).get(price, {}).get(k, 0)

							elif mod.get("ref_num") >= 0 and not mod.get("from_item") and mod.get("change_quantity") > 0:
								# adding free ticket to existing order
								if not mod.get("mark_as_paid"):
									item_name = " - ".join([*mod.to_item.split(" - ", 2)[:-1], "Free"])
									if item_sums.get(item_name) and item_sums.get(item_name).get(0):
										for k, v in {"amount": mod.get("change_quantity", 0), "discounts": 0}.items():
											item_sums[item_name][0][k] = item_sums[item_name][0][k] + v
									elif item_sums.get(item_name):
										item_sums[item_name][0] = {"amount": mod.get("change_quantity", 0), "discounts": 0}
									else:
										item_sums[item_name] = {0: {"amount": mod.get("change_quantity", 0), "discounts": 0}}
							elif mod.get("change_quantity") < 0 and (mod.get("from_item") == mod.get("to_item") or not mod.get("from_item")):
								# full ticket refund
								if mod.get("from_item") == mod.get("to_item"):
									# option for changing paid ticket to free one.
									item_name = " - ".join([*mod.get("to_item", "").split(" - ", 2)[:-1], "Free"])
									if item_sums.get(item_name) and item_sums.get(item_name).get(0):
										for k, v in {"amount": mod.get("change_quantity", 0), "discounts": 0}.items():
											item_sums[item_name][0][k] = item_sums[item_name][0][k] + v
									elif item_sums.get(item_name):
										item_sums[item_name][0] = {"amount": mod.get("change_quantity", 0), "discounts": 0}
									else:
										item_sums[item_name] = {0: {"amount": mod.get("change_quantity", 0), "discounts": 0}}

								price, from_dict = list(item_sums[mod.get("to_item")].items())[0]
								refund_me = {
									"amount": mod.get("change_quantity"),
									"discounts": from_dict.get("discounts") * mod.get(
										"change_quantity") / from_dict.get("amount")
								}
								for k, v in refund_me.items():
									# item_sums[mod.get("to_item")][price][k] = from_dict[k] - v
									item_sums[mod.get("to_item")] = item_sums.get(mod.get("to_item"), {})
									item_sums[mod.get("to_item")][price] = item_sums[mod.get("to_item")].get(price, {})
									item_sums[mod.get("to_item")].get(price, {})[k] = v + item_sums.get(mod.get("to_item"), {}).get(price, {}).get(k, 0)
								expected_refunds += price * abs(mod.get("change_quantity"))

				# pprint(item_sums)
				refunds += item_refunds
				for k, v in item_sums.items():
					if sums.get(k):
						for key, value in v.items():
							for key2, value2 in value.items():
								sums[k][key][key2] = sums[k][key][key2] + value2
					else:
						sums[k] = v

			if foh_order:
				if not is_cash:
					for tender in order["tenders"]:
						foh_payment_ids.add(tender["id"])
				else:
					for tender in order["tenders"]:
						if tender.get("status") == "COMPLETED":
							foh_totals["cash"] += int(tender["amount_money"]["amount"])

	non_square_cash_total = 0

	for ref, mod_list in mods.items():
		for mod in mod_list:
			if ref < 0:
				include_mod = False
				# cash paid at door without square order
				cost = 0
				if mod.get("mark_as_paid") == "CASH":
					include_mod = True
					item_name = mod.get("to_item")

					year = show.date.year
					_, day_raw, month_raw, time_raw = item_name.split(" - ")[1].split(" ")
					months = {
						"Jan": 1, "Feb": 2, "Mar": 3, "Apr": 4, "May": 5, "Jun": 6, "Jul": 7, "Aug": 8, "Sep": 9,
						"Oct": 10, "Nov": 11, "Dec": 12
					}
					perf_date = datetime(year=year, month=months[month_raw], day=int(day_raw[:-2]),
					                     hour=int(time_raw.split(":")[0]) + 12 * int(time_raw[-2:] == "pm"),
					                     minute=int(time_raw.split(":")[1].split("pm")[0]))
					performance = db.session.query(Performance).filter(Performance.date == perf_date).first()
					cost = performance.ticket_pricing.get(item_name.split(" - ")[-1], 0)

					# print(mod.get("ref_num"), cost, mod.get("change_quantity"), cost * mod.get("change_quantity"))
					# print(mod.get("ref_num"), len(mod_list))
					non_square_cash_total += cost * mod.get("change_quantity")

				# free ticket(s) with no existing Square order
				elif not mod.get("mark_as_paid"):
					include_mod = True
					item_name = " - ".join([*mod.get("to_item").split(" - ", 2)[:-1], "Free"])

				if include_mod:
					for k, v in {"amount": mod.get("change_quantity"), "discounts": 0}.items():
						sums[item_name] = sums.get(item_name, {})
						sums[item_name][cost] = sums[item_name].get(cost, {})
						sums[item_name].get(cost, {})[k] = v + sums.get(item_name, {}).get(cost, {}).get(k, 0)

	# data = None
	# totals = None
	# pos_sums = {}

	errors = 0
	payments = []
	for location in ["0W6A3GAFG53BH", "M1D6QJY6BHW9R", app.envs.square_webstore_location]:
		flag = True
		cursor = ""
		while flag:
			if cursor:
				result = app.square.payments.list_payments(
					begin_time=start_date.strftime(square_date_format),
					end_time=end_date.strftime(square_date_format),
					location_id=location,
					cursor=cursor
				)
			else:
				result = app.square.payments.list_payments(
					begin_time=start_date.strftime(square_date_format),
					end_time=end_date.strftime(square_date_format),
					location_id=location
				)
			if result.is_error():
				# print(result.errors)
				errors += 1
				flag = False
			else:
				payments += list(result.body.get("payments") or [])
				if not (cursor := result.body.get("cursor")):
					flag = False

	totals = {
		"paid": 0,
		"cash": non_square_cash_total,
		"fees": 0,
		"expected_refunds": expected_refunds,
		"actual_refunds": 0,
		"net": 0
	}

	other_sum = 0
	# point_of_sale_order_ids = [*pos_card_orders]
	point_of_sale_order_ids = {}
	flag = True
	for payment in payments:
		if payment["id"] in payment_ids:
			# print(payment["id"])
			# if payment["id"] == "B8ElDJsNy9MFvar9aukjqKOaPVVZY":
			# 	print("REFUND???")
			# 	pprint(payment)
			# 	flag=False
			if payment["status"] == "COMPLETED":
				try:
					fee = 0
					paid = 0
					refund = 0
					cash = 0
					if payment["source_type"] != "CASH":
						totals["fees"] += (fee := int(sum([i["amount_money"]["amount"] for i in payment["processing_fee"]])))
						totals["paid"] += (paid := int(payment["amount_money"]["amount"]))
					else:
						totals["cash"] += (cash := int(payment["amount_money"]["amount"]))
					totals["actual_refunds"] += (refund := int(payment.get("refunded_money", {}).get("amount", 0)))
					totals["net"] += paid + cash - fee - refund
				except KeyError as e:
					errors += 1
					# pprint(payment)
					print(e)
			else:
				# print(payment["status"])
				pass
		elif payment["id"] in foh_payment_ids:
			if (payment["status"] == "COMPLETED" and payment["application_details"] == {
				'square_product': 'SQUARE_POS'
			} and payment["amount_money"]["amount"] > 0
					and end_date - timedelta(weeks=4) <= datetime.strptime(payment["created_at"], square_date_format) <= end_date):
				try:
					if payment.get("source_type") == "CARD":
						if flag:
							pprint(payment)
							flag = False
						foh_totals["refunds"] += (refund := payment.get("refunded_money", {}).get("amount", 0))
						foh_totals["paid"] += (paid := int(payment["amount_money"]["amount"]))
						foh_totals["fees"] += (fee := int(sum([i["amount_money"]["amount"] for i in payment.get("processing_fee", [])])))

						foh_totals["net"] += paid - refund - fee
					else:
						foh_totals["cash"] += (cash := int(payment["amount_money"]["amount"]))
						foh_totals["net"] += cash
					point_of_sale_order_ids[payment.get("order_id")] = payment
				except KeyError as e:
					errors += 1
					# pprint(payment)
					print(e)
			elif payment["status"] == "COMPLETED" and payment["amount_money"]["amount"] > 0:
				# print(payment["id"])
				# other_ids.append(payment.get("order_id"))
				other_sum += payment["amount_money"]["amount"]
		else:
			point_of_sale_order_ids[payment.get("order_id")] = payment
			# pprint(payment)
			# TODO: check if payment is FOH using batch retrieve orders.

	# print("other sum", other_sum)
	#
	# print("SUMS:")
	# pprint(sums)
	# print("REFUNDS:")
	# pprint(refunds)
	# print("EXPECTED REFUNDS:")
	# pprint(expected_refunds)
	# print("TOTALS:")
	# pprint(totals)
	# print("FOH TOTALS:")
	# pprint(foh_totals)

	return {
		"code": 200,
		"msg": "Success",
		"results": {
			"showTitle": show.title,
			"sums": sums,
			"totals": totals,
			"foh_totals": foh_totals,
		}
	}


@bp.get("/members/payouts")
def payouts():
	check_page_permission("bookings")
	results = []
	for location in [
		{"id": "FNM565VJRFTRD", "name": "Box Office",},
		{"id": "BCDSH89GJ3PJB", "name": "Membership",},
		{"id": "0W6A3GAFG53BH",	"name": "Online",},
		{"id": "M1D6QJY6BHW9R", "name": "Players", },
		{"id": "LKMBSB8V7F9VG", "name": "SP Website",},
		{"id": "XSQN38EEYZMJQ", "name": "Treasurer",}
	]:
		result = {**location}
		batch = app.square_new.payouts.list(
			begin_time=request.args.get("begin"),
			end_time=request.args.get("end"),
			sort_order="ASC",
			location_id=location["id"]
		)
		if batch.items is not None:
			payouts = [payout for payout in batch.items]
			payouts_results = []
			for payout in payouts:
				raw = app.square_new.payouts.list_entries(payout_id=payout.id, sort_order="ASC")
				payments = []
				for item in raw.items:
					payments.append(deep_to_dict(dict(item)))
				payout_dict = deep_to_dict(dict(payout))
				payout_dict["entries"] = payments
				payouts_results.append(payout_dict)
			result["payouts"] = payouts_results
			results.append(result)
	return results


def deep_to_dict(obj: dict):
	keys_to_delete = []
	for key, value in obj.items():
		if type(value) not in [str, int, float, bool, list, type(None)]:
			obj[key] = deep_to_dict(dict(value))
		else:
			if not isinstance(value, type(None)):
				obj[key] = value
			else:
				keys_to_delete.append(key)

	for key in keys_to_delete:
		del obj[key]

	return obj

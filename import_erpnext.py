"""Normalize a saved bundle of ERPNext Bin, Sales Order and Purchase Order documents."""
import argparse
from collections import defaultdict
import json
from datetime import date
from pathlib import Path

ORDERS = [
    ("Sales Order", "sales", "delivered_qty", "customer", "delivery_date"),
    ("Purchase Order", "purchase", "received_qty", "supplier", "schedule_date"),
]

def convert(bundle, warehouse, as_of):
    items = {}
    orders = []
    for b in bundle["Bin"]:
        if b["warehouse"] != warehouse:
            continue
        sku = b["item_code"]
        if sku in items:
            raise ValueError("Duplicate bin for " + sku)
        items[sku] = dict(sku=sku, name=b.get("item_name") or sku,
                          family=b.get("item_group") or "Stock", qty=float(b["actual_qty"]), bin=b["name"])
    for doctype, kind, fulfilled, party, schedule in ORDERS:
        for doc in bundle[doctype]:
            if doc["docstatus"] != 1 or doc.get("status") in {"Closed", "Completed", "On Hold"}:
                continue
            for line in doc["items"]:
                if line.get("warehouse") != warehouse:
                    continue
                sku = line["item_code"]
                if sku not in items:
                    raise ValueError("Missing stock bin for " + sku)
                remaining = (float(line["qty"]) - float(line[fulfilled])) * float(line["conversion_factor"])
                if remaining <= 0:
                    continue
                due = date.fromisoformat(str(line.get(schedule) or doc[schedule]))
                orders.append(dict(id=doc["name"] + "/" + str(line["idx"]), sku=sku,
                                   day=max(0, (due-as_of).days), qty=round(remaining, 6),
                                   type=kind, party=doc[party]))
    if not items:
        raise ValueError("No bins in selected warehouse")
    return {"asOf": as_of.isoformat(), "warehouse": warehouse, "items": list(items.values()), "orders": orders}


def read_erpnext_v16(site, sites_path, warehouse):
    import erpnext
    import frappe

    if erpnext.__version__.split(".")[0] != "16":
        raise ValueError("Direct export requires an ERPNext v16 Bench.")
    try:
        frappe.init(site=site, sites_path=str(sites_path.resolve()))
        frappe.connect()
        bins = frappe.get_all("Bin", filters={"warehouse": warehouse},
                              fields=["name", "warehouse", "item_code", "actual_qty"], page_length=0)
        item_codes = [row.item_code for row in bins]
        items = frappe.get_all("Item", filters={"name": ["in", item_codes]},
                               fields=["name", "item_name", "item_group"], page_length=0) if item_codes else []
        catalog = {item.name: item for item in items}
        for row in bins:
            item = catalog.get(row.item_code, {})
            row.update(item_name=item.get("item_name"), item_group=item.get("item_group"))

        bundle = {"Bin": bins}
        for doctype, _, fulfilled, party, schedule in ORDERS:
            by_parent = defaultdict(list)
            lines = frappe.get_all(
                f"{doctype} Item", filters={"parenttype": doctype, "parentfield": "items", "warehouse": warehouse, "docstatus": 1},
                fields=["parent", "idx", "item_code", "warehouse", "qty", "conversion_factor", fulfilled, schedule],
                order_by="parent asc, idx asc", page_length=0,
            )
            for line in lines:
                by_parent[line.parent].append(line)
            orders = frappe.get_all(
                doctype, filters={"name": ["in", list(by_parent)], "docstatus": 1},
                fields=["name", "docstatus", "status", party, schedule], page_length=0,
            ) if by_parent else []
            for order in orders:
                order["items"] = by_parent[order.name]
            bundle[doctype] = orders
        return bundle
    finally:
        frappe.destroy()


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("bundle", type=Path, nargs="?")
    cli.add_argument("--site", help="Read from an ERPNext v16 site using its Bench Python.")
    cli.add_argument("--sites-path", type=Path, default=Path("sites"))
    cli.add_argument("--warehouse", required=True)
    cli.add_argument("--as-of", required=True, type=date.fromisoformat)
    cli.add_argument("--output", required=True, type=Path)
    args = cli.parse_args()
    if bool(args.bundle) == bool(args.site):
        cli.error("provide either a saved bundle or --site")
    bundle = (read_erpnext_v16(args.site, args.sites_path, args.warehouse) if args.site
              else json.loads(args.bundle.read_text(encoding="utf-8-sig")))
    result = convert(bundle, args.warehouse, args.as_of)
    with args.output.open("x", encoding="utf-8") as output:
        json.dump(result, output, indent=2)

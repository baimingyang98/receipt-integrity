"""Regenerate the small wholly synthetic dataset shipped with the demo."""
import json
from pathlib import Path

from openpyxl import Workbook

from benchmark import receipt_card


HERE=Path(__file__).with_name("examples")
DATE="2026-11-18"
OLD="2026-10-27"


def doc(ref, merchant, day, number, items, subtotal, service, total):
    return {"ref":ref,"merchant":merchant,"date":day,"number":number,
            "reading":{"items":items,"subtotal":subtotal,"service":service,"total":total}}


library = [
    doc("R-01","TEST CAFE",DATE,"SL-001",["80.00","70.00"],"150.00","0.00","150.00"),
    doc("R-02","TEST CARS",DATE,"NP-447",["100.00","50.00"],"150.00","14.00","184.00"),
    doc("R-03","TEST TAXI",OLD,"TX-552",["52.00","40.00"],"92.00","0.00","92.00"),
    doc("R-04","TEST BISTRO",DATE,"GB-226",["120.00","60.00"],"180.00","0.00","180.00"),
    doc("R-05","TEST PARKING",DATE,"IP-117",["40.00","25.00"],"65.00","0.00","65.00"),
    doc("R-07","METRO TEST",DATE,"MT-231",["44.00","44.00"],"88.00","0.00","88.00"),
    doc("R-10","SUPPLY TEST","2026-11-17","OS-342",["120.00","100.00"],"220.00","0.00","220.00"),
    doc("R-11","TEST TRANSPORT",DATE,"NT-378",["60.00","48.00"],"108.00","0.00","108.00"),
    doc("R-12","TEST STATIONERY",DATE,"MS-612",["150.00","62.50"],"212.50","0.00","212.50"),
]
rows = [
    ("NOV-01","meals",DATE,"150.00","R-01","TEST CAFE"),
    ("NOV-02","travel",DATE,"184.00","R-02","TEST CARS"),
    ("NOV-03","travel",OLD,"92.00","R-03","TEST TAXI"),
    ("NOV-04","meals",DATE,"180.00","R-04","TEST BISTRO"),
    ("NOV-05","travel",DATE,"75.00","R-05","TEST PARKING"),
    ("NOV-06","supplies",DATE,"32.00","R-06","TEST DEPOT"),
    ("NOV-07","travel",DATE,"88.00","R-07","METRO TEST"),
    ("NOV-08","travel",DATE,"88.00","R-07","METRO TEST"),
    ("NOV-09","meals",DATE,"60.00","R-09","TEST CANTEEN"),
    ("NOV-10","supplies",DATE,"220.00","R-10","SUPPLY TEST"),
    ("NOV-11","travel",DATE,"108.00","","TEST TRANSPORT"),
    ("NOV-12","supplies",DATE,"212.50","R-12","TEST STATIONERY"),
]

if __name__ == "__main__":
    (HERE/"november").mkdir(parents=True,exist_ok=True)
    for d in library:
        receipt_card(d,"DejaVuSansMono.ttf").save(HERE/"november"/(d["ref"]+".png"))
    (HERE/"policy.json").write_text(json.dumps({"meals":"150.00","travel":"250.00","supplies":"400.00"},indent=2))
    (HERE/"october.json").write_text(json.dumps([library[2]],indent=2))
    (HERE/"october.csv").write_text("claim_id,category,date,amount,receipt_ref,merchant\nOCT-041,travel,2026-10-27,92.00,R-03,TEST TAXI\n")
    workbook=Workbook()
    workbook.active.append(("claim_id","category","date","amount","receipt_ref","merchant"))
    for row in rows:
        workbook.active.append(row)
    workbook.save(HERE/"november.xlsx")

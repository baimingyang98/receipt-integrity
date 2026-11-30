"""Run the bundled October-to-November demonstration and write the evidence reports."""
from pathlib import Path
import tempfile

from image_reader import read_images
from inputs import read_claims, read_json_receipts, read_policy
from project import connect, get_report, record, run, write_report


def main():
    root = Path(__file__).resolve().parent / "examples"
    out = Path(tempfile.mkdtemp(prefix="ftec5660-demo-", dir=Path.cwd()))
    db = connect(out / "audit.sqlite")
    try:
        caps = read_policy(root / "policy.json")
        oct_claims = read_claims(root / "october.csv")
        oct_docs = read_json_receipts(root / "october.json")
        october = run(db,"2026-10",oct_claims,oct_docs,caps,claim_source="october.csv",policy_source="policy.json")
        record(db,october["run_id"],"OCT-041","Demo clerk","reimbursed","Previously paid in the synthetic October batch.")
        write_report(get_report(db,october["run_id"]),out / "october.json")
        nov_claims = read_claims(root / "november.xlsx")
        november = run(db,"2026-11",nov_claims,read_images(root / "november"),caps,
                       claim_source="november.xlsx",policy_source="policy.json")
        write_report(november,out / "november.json")
        print(f"November run: {november['run_id']}")
        print(f"Open the exception queue: {out / 'november.html'}")
        print(f"Local audit register: {out / 'audit.sqlite'}")
    finally:
        db.close()


if __name__ == "__main__":
    main()

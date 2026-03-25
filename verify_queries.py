"""Quick verification of query_engine against the populated database."""
import sys
sys.stdout.reconfigure(encoding="utf-8")

from query_engine import (
    get_database_stats, get_applications_by_area, search_applications,
    get_monthly_summary, get_highlights, get_applications_by_applicant,
    get_approval_rate_by_area,
)

SEP = "=" * 62

print(SEP)
print("DATABASE OVERVIEW")
print(SEP)
stats = get_database_stats()
for k, v in stats.items():
    if k != "top_areas_by_activity":
        print(f"  {k}: {v}")
print("  top_areas_by_activity:")
for a in stats["top_areas_by_activity"]:
    print(f"    {a['area']:25s} {a['n']} applications")

print()
print(SEP)
print("Q1: Which areas had the most received applications?")
print(SEP)
for r in get_applications_by_area(source_type="received", top_n=10):
    print(f"  {r['area']:30s} total={r['total']:3d}  eis={r['eis_count']}  prot={r['prot_count']}")

print()
print(SEP)
print("Q2: Applications from O Malley Construction")
print(SEP)
for r in search_applications(applicant="Malley"):
    print(f"  [{r['week_label']}] {r['file_number']:12s} {r['source_type']:12s} area={r['area']}")
    print(f"    {r['description'][:90]}...")

print()
print(SEP)
print("Q3: All EIS-required applications")
print(SEP)
for r in search_applications(eis_only=True, source_type="received"):
    print(f"  [{r['week_label']}] {r['file_number']:12s} applicant={r['applicant']}")
    print(f"    area={r['area']} | {r['description'][:80]}...")

print()
print(SEP)
print("Q4: Weekly trend - application volumes and approval rate")
print(SEP)
for r in get_monthly_summary():
    print(f"  {r['week_label']:38s} recv={r['received_count']:3d}  "
          f"granted={r['granted_count']:3d}  refused={r['refused_count']:2d}  "
          f"rate={r['approval_rate']}%")

print()
print(SEP)
print("Q5: Most active applicants (all time)")
print(SEP)
for r in get_applications_by_applicant(top_n=8):
    print(f"  {r['applicant']:35s} total={r['total_applications']:3d}  types={r['types']}")

print()
print(SEP)
print("Q6: Approval rate by area")
print(SEP)
for r in get_approval_rate_by_area():
    print(f"  {r['area']:30s} recv={r['received']:3d}  "
          f"granted={r['granted']:3d}  refused={r['refused']:2d}  "
          f"rate={r['approval_rate_pct']}%")

print()
print(SEP)
print("Q7: Large development highlights")
print(SEP)
for r in get_highlights(flag_type="Large Development", limit=5):
    print(f"  [{r['week_label']}] {r['file_number']} - {r['applicant']}")
    print(f"    area={r['area']}  flags={r['flags']}")
    print(f"    {r['description'][:90]}...")
    print()

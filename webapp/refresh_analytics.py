"""Recompute cached analytics snapshots (flavor-interest dashboard). Run hourly by cron;
CPU-only Mongo aggregation, no GPU — safe to run alongside transcription/enrichment.

  cd /mnt/projects/dev/cigar-aficionado-db && .venv/bin/python -m webapp.refresh_analytics
"""
from webapp.cs import refresh_flavor_demand, refresh_prescriptive
from webapp.demand import refresh as refresh_manufacturer_demand

if __name__ == "__main__":
    d = refresh_flavor_demand()
    p = refresh_prescriptive()
    m = refresh_manufacturer_demand()
    print(f"[analytics] refreshed at {d.get('built_at')}: "
          f"{len(d.get('families', []))} families, {d.get('total_cigars')} cigars, "
          f"{d.get('total_demand')} comments | prescriptive: {len(p.get('expand', []))} expand, "
          f"{len(p.get('value', []))} value picks | demand: {m.get('n_manufacturers')} makers, "
          f"{m.get('total_attributed')} posts", flush=True)

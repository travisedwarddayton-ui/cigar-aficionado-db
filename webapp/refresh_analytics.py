"""Recompute cached analytics snapshots (flavor-interest dashboard). Run hourly by cron;
CPU-only Mongo aggregation, no GPU — safe to run alongside transcription/enrichment.

  cd /mnt/projects/dev/cigar-aficionado-db && .venv/bin/python -m webapp.refresh_analytics
"""
from webapp.cs import refresh_flavor_demand

if __name__ == "__main__":
    d = refresh_flavor_demand()
    print(f"[analytics] refreshed flavor_demand at {d.get('built_at')}: "
          f"{len(d.get('families', []))} families, {d.get('total_cigars')} cigars, "
          f"{d.get('total_demand')} comments", flush=True)

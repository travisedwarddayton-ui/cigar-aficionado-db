"""Incremental sync — keeps the serving layer (Mongo cigar_master + the `cigar` graph)
fresh as the ingestion daemons write into the build-source graphs.

  posts delta   : new/recently-updated cigar_knowledge Post nodes → cigar_master.posts
  cigars refresh: change-gated master_doc + graph_layer rebuild (idempotent, src_hash-skip)

Run as a daemon via run_sync_layer.sh (flock single-instance).
"""

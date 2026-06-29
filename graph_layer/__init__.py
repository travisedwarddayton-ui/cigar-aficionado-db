"""Unified cigar graph layer — the SINGLE FalkorDB graph that mirrors the Mongo cigar fact
collection (`cigar_master.cigars`) as one :Cigar node per unique cigar, carrying a 4096-d
Qwen3-Embedding-8B vector and facet edges, linked back to Mongo by `Cigar.id == _id`.

Graph is the semantic/relationship layer (vector similarity + facet traversal); Mongo holds
the full facts. Supersedes the cigar_knowledge + cigarscanner graphs.
"""

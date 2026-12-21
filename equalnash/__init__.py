"""Equal Nashville — community event aggregation.

Reads public posts from a curated list of Nashville organizing accounts on
Instagram, extracts the events described in them, collapses the several posts
that describe one gathering into a single record, publishes a calendar site,
and posts a roundup card to Instagram (and optionally the Facebook Page).

Deliberately a separate process from the Quantum Curator: different sources,
different content, different cadence, different credentials. The only thing
the two share in spirit is the pipeline shape.
"""

__version__ = "0.1.0"

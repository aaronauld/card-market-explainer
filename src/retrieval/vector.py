"""Embedding retrieval: find the chunks closest to a question in pgvector."""
import threading
from collections import OrderedDict

from src.db import connection
from src.ingest.common import read_env
from src.retrieval.voyage import embed


def to_pgvector(vector):
    return "[" + ",".join(str(x) for x in vector) + "]"


# Most query vectors kept at once. Each is 1024 Python floats, about 33 KB, so 500 is
# about 17 MB. The evals embed at most a few dozen questions up front with prepare();
# the API's queries are written by Claude and rarely repeat, so a bigger cache would
# mostly hold vectors that are never used again. Load tests showed the unbounded cache
# growing by about 67 KB per request until the server ran out of memory.
MAX_CACHED_QUERIES = 500


class VectorSearch:
    def __init__(self, strategy="whole_doc"):
        self.strategy = strategy
        self.env = read_env()
        # Oldest first: when it is full, the least recently used vector is dropped.
        self.query_cache = OrderedDict()
        self.cache_lock = threading.Lock()   # the API searches from many threads at once

    def remember(self, query, vector):
        with self.cache_lock:
            self.query_cache[query] = vector
            self.query_cache.move_to_end(query)
            while len(self.query_cache) > MAX_CACHED_QUERIES:
                self.query_cache.popitem(last=False)

    def cached(self, query):
        with self.cache_lock:
            vector = self.query_cache.get(query)
            if vector is not None:
                self.query_cache.move_to_end(query)
            return vector

    def prepare(self, queries):
        """Embed many questions in one API request and remember their vectors."""
        vectors = embed(queries, "query", self.env["VOYAGE_API_KEY"])
        for query, vector in zip(queries, vectors):
            self.remember(query, vector)

    def search(self, query, k=5):
        """Return the top k (doc_id, similarity) pairs, best first.
        A document's similarity is that of its closest chunk."""
        query_vector = self.cached(query)
        if query_vector is None:
            query_vector = embed([query], "query", self.env["VOYAGE_API_KEY"])[0]
            self.remember(query, query_vector)
        # Borrow a pooled connection per search, so searches from different requests
        # can run at the same time instead of queueing on one shared connection.
        with connection() as conn:
            rows = conn.execute(
                "SELECT doc_id, min(embedding <=> %s::vector) AS distance "
                "FROM chunks WHERE strategy = %s "
                "GROUP BY doc_id ORDER BY distance LIMIT %s",
                (to_pgvector(query_vector), self.strategy, k),
            ).fetchall()
        return [(doc_id, 1 - distance) for doc_id, distance in rows]

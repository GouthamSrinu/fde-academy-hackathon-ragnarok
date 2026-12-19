"""The document index: one SQLite file with chunk text, metadata columns, an FTS5 keyword index and embeddings.

Retrieval = metadata filter (in SQL, before ranking) -> BM25 (FTS5) + dense embeddings -> reciprocal rank fusion ->
cross-encoder rerank. Embeddings are cached by chunk-text hash under cache/embeddings/, so a restart (or a judge's
changed data room) only embeds chunks it has not seen.
"""
import hashlib
import json
import re
import sqlite3
import threading
from dataclasses import dataclass

import numpy as np

from . import config

STOP = set("a an the of to in on for and or is are was were be by with at from as that this it its what which who whom "
           "how much many does do did can could should would will may might must under over into than then there "
           "their my our your his her they them we you i me".split())


@dataclass
class Hit:
    id: int
    file: str
    locator: str
    text: str
    doc_type: str
    status: str
    owner: str
    acl: str
    region: str
    authority: int
    flags: str
    score: float = 0.0

    @property
    def source(self):
        return f"{self.file}, {self.locator}"


class Index:
    def __init__(self, path=None):
        self.path = str(path or config.INDEX_PATH)
        self.conn = sqlite3.connect(self.path, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.Lock()
        self.vectors = None
        self.ids = []
        self.embedder = None
        self.reranker = None

    # ------------------------------------------------------------ build
    def build(self, docs, log=print):
        c = self.conn
        c.executescript("""
            drop table if exists chunks; drop table if exists docs; drop table if exists fts;
            create table docs (file text, relpath text primary key, sha text, kind text, reader text, doc_type text,
                title text, status text, owner text, acl text, region text, version text, issued text,
                effective_from text, authority int, notes text, flags text);
            create table chunks (id integer primary key, file text, relpath text, locator text, text text,
                doc_type text, status text, owner text, acl text, region text, authority int, flags text,
                issued text, hash text);
            create virtual table fts using fts5(text, locator, file, content='chunks', content_rowid='id',
                tokenize='porter unicode61');
        """)
        rows = []
        for d in docs:
            c.execute("insert into docs values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
                d.file, d.relpath, d.sha, d.kind, d.reader, d.doc_type, d.title, d.status, d.owner, d.acl, d.region,
                d.version, d.issued.isoformat() if d.issued else None,
                d.effective_from.isoformat() if d.effective_from else None, d.authority, json.dumps(d.notes),
                json.dumps(d.flags)))
            if d.status == "pending":
                continue
            for u in d.units:
                status = u.status or d.status
                text = f"[{d.file} | {u.locator}]\n{u.text}"
                h = hashlib.sha256(text.encode()).hexdigest()
                rows.append((d.file, d.relpath, u.locator, text, d.doc_type, status, d.owner, d.acl, d.region,
                             d.authority if not u.status else min(d.authority, 5), json.dumps(d.flags),
                             d.issued.isoformat() if d.issued else None, h))
        c.executemany("insert into chunks (file, relpath, locator, text, doc_type, status, owner, acl, region, "
                      "authority, flags, issued, hash) values (?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        c.execute("insert into fts(fts) values('rebuild')")
        c.commit()
        log(f"indexed {len(rows)} chunks")
        if config.USE_EMBEDDINGS:
            self._embed_all(log)

    def _embed_all(self, log):
        try:
            from sentence_transformers import SentenceTransformer
        except Exception as e:
            log(f"embeddings off: {type(e).__name__}")
            return
        self.embedder = self.embedder or SentenceTransformer(config.EMBED_MODEL, device="cpu")
        cache_path = config.CACHE_DIR / "embeddings" / (re.sub(r"\W+", "_", config.EMBED_MODEL) + ".npz")
        cache = {}
        if cache_path.exists():
            z = np.load(cache_path, allow_pickle=False)
            cache = dict(zip(z["keys"].tolist(), z["vecs"]))
        rows = self.conn.execute("select id, text, hash from chunks order by id").fetchall()
        todo = [r for r in rows if r["hash"] not in cache]
        if todo:
            vecs = self.embedder.encode([r["text"][:2000] for r in todo], batch_size=32, normalize_embeddings=True,
                                        show_progress_bar=False)
            for r, v in zip(todo, vecs):
                cache[r["hash"]] = v.astype(np.float32)
            cache_path.parent.mkdir(parents=True, exist_ok=True)
            np.savez_compressed(cache_path, keys=np.array(list(cache.keys())), vecs=np.stack(list(cache.values())))
        self.ids = [r["id"] for r in rows]
        self.vectors = np.stack([cache[r["hash"]] for r in rows]) if rows else None
        log(f"embeddings: {len(rows)} chunks ({len(todo)} new)")

    def _rerank_model(self):
        if self.reranker is None and config.USE_RERANKER:
            try:
                from sentence_transformers import CrossEncoder
                self.reranker = CrossEncoder(config.RERANK_MODEL, device="cpu")
            except Exception:
                self.reranker = False
        return self.reranker or None

    # ------------------------------------------------------------ search
    def _where(self, role, include_inactive, doc_types, files):
        clauses, params = [], []
        if not include_inactive:
            clauses.append("status not in ('draft','archived','proposed','superseded','unreadable','noise','pending')")
            clauses.append("owner = 'lanesure'")
        if role == "customer":
            clauses.append("acl = 'all'")
        elif role == "claims_executive":
            clauses.append("acl in ('all','staff')")
        if doc_types:
            clauses.append(f"doc_type in ({','.join('?' * len(doc_types))})")
            params += list(doc_types)
        if files:
            clauses.append("(" + " or ".join("file like ?" for _ in files) + ")")
            params += [f"%{f}%" for f in files]
        return (" and ".join(clauses) or "1=1"), params

    def search(self, query, role="claims_manager", k=8, include_inactive=False, doc_types=None, files=None,
               rerank=True, dense=True, bm25=True, authority=True, dedupe=True):
        """Hybrid search. The keyword switches exist so eval/retrieval_eval.py can measure each stage."""
        use_bm25, use_dense = bm25, dense
        where, params = self._where(role, include_inactive, doc_types, files)
        allowed = {r["id"] for r in self.conn.execute(f"select id from chunks where {where}", params)}
        if not allowed:
            return []
        terms = [t for t in re.findall(r"[a-z0-9][a-z0-9.-]*", query.lower()) if t not in STOP and len(t) > 1]
        bm25 = []
        if terms and use_bm25:
            fts_q = " OR ".join('"' + t.replace('"', "") + '"' for t in terms)
            try:
                rows = self.conn.execute(
                    f"select chunks.id from fts join chunks on chunks.id = fts.rowid where fts match ? and {where} "
                    f"order by bm25(fts) limit 60", [fts_q] + params).fetchall()
                bm25 = [r[0] for r in rows]
            except sqlite3.OperationalError:
                bm25 = []
        dense = []
        if use_dense and self.vectors is not None and self.embedder is not None:
            qv = self.embedder.encode(["Represent this sentence for searching relevant passages: " + query],
                                      normalize_embeddings=True)[0]
            sims = self.vectors @ qv
            order = np.argsort(-sims)
            dense = [self.ids[i] for i in order if self.ids[i] in allowed][:60]
        fused = {}
        for ranked in (bm25, dense):
            for rank, cid in enumerate(ranked):
                fused[cid] = fused.get(cid, 0) + 1.0 / (60 + rank)
        cand = sorted(fused, key=lambda c: -fused[c])[:40]
        hits, seen = [], set()
        for cid in cand:
            h = self._hit(cid, fused[cid])
            body = re.sub(r"\W+", " ", h.text.split("\n", 1)[-1].lower())
            body = re.sub(r"^\s*part [a-z] [^\n]{0,60}?(?=[a-z]\d)", "", body)
            body = re.sub(r"claims desk weekly bulletin week of \d+ \w+ \d+", "", body).strip()
            if dedupe and body in seen:
                continue  # the same sentence repeated in many weekly bulletins counts once
            seen.add(body)
            hits.append(h)
        hits = hits[:30]
        model = self._rerank_model() if rerank else None
        if model and hits:
            scores = model.predict([(query, h.text[:1500]) for h in hits])
            for h, s in zip(hits, scores):
                h.score = float(s)
        else:
            for h in hits:
                h.score = h.score * 100
        # authority prior: a clause of the wording should outrank a bulletin or the FAQ that paraphrases it
        for h in hits:
            h.score += (h.authority or 0) / 60.0 if authority else 0.0
        hits.sort(key=lambda h: -h.score)
        return hits[:k]

    def _hit(self, cid, score):
        r = self.conn.execute("select * from chunks where id=?", (cid,)).fetchone()
        return Hit(r["id"], r["file"], r["locator"], r["text"], r["doc_type"], r["status"], r["owner"], r["acl"],
                   r["region"], r["authority"], r["flags"], score)

    def chunks(self, doc_type=None, file_like=None, include_inactive=True):
        sql, params = "select * from chunks where 1=1", []
        if doc_type:
            sql += " and doc_type=?"
            params.append(doc_type)
        if file_like:
            sql += " and file like ?"
            params.append(f"%{file_like}%")
        if not include_inactive:
            sql += " and status not in ('draft','archived','proposed','superseded','unreadable','noise','pending')"
        return [self._hit(r["id"], 0) for r in self.conn.execute(sql + " order by id", params)]

    def docs(self):
        return [dict(r) for r in self.conn.execute("select * from docs order by relpath")]

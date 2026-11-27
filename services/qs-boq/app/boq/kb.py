"""QS knowledge base: thesaurus, recipes, policy and learned mappings.

Shipped defaults live in app/boq/knowledge/. A company's own knowledge lives in KNOWLEDGE_DIR
(default /data/qs-knowledge) and is layered on top:
  synonyms.json / recipes.json  -> groups and recipes are added to the defaults
  policy.json                   -> keys override the defaults
  mappings/<library>.json       -> learned "this bill wording = this rate" decisions
"""
import json
import os
import re
import time

HERE = os.path.join(os.path.dirname(__file__), "knowledge")


def _load(name, d):
    p = os.path.join(d, name)
    return json.load(open(p)) if os.path.exists(p) else None


class Knowledge:
    def __init__(self, company_dir=None, policy_overrides=None):
        self.dir = company_dir or os.environ.get("KNOWLEDGE_DIR", "/data/qs-knowledge")
        syn = _load("synonyms.json", HERE)
        csyn = _load("synonyms.json", self.dir) or {}
        self.groups = syn["groups"] + csyn.get("groups", [])
        self.phrases = syn["phrases"] + csyn.get("phrases", [])
        self._phr = [(re.compile(r"\b" + re.escape(a.lower()) + r"\b"), b.lower()) for a, b in self.phrases]
        self.word = {}
        for g in self.groups:
            for w in g:
                self.word.setdefault(w.lower(), g[0].lower())
        rec = _load("recipes.json", HERE)
        crec = _load("recipes.json", self.dir) or {}
        ids = {r["id"] for r in crec.get("recipes", [])}
        self.recipes = crec.get("recipes", []) + [r for r in rec["recipes"] if r["id"] not in ids]
        self.policy = _load("policy.json", HERE)
        cp = _load("policy.json", self.dir) or {}
        self.policy.update({k: v for k, v in cp.items() if not k.startswith("_")})
        self.policy.update(policy_overrides or {})

    # ------------------------------------------------------------- text
    def canon_text(self, t):
        t = (t or "").lower()
        for rx, b in self._phr:
            t = rx.sub(b, t)
        return t

    def canon_word(self, w):
        return self.word.get(w, w)

    # ------------------------------------------------------------- learned mappings
    def _mpath(self, library_key):
        safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", library_key or "default")
        return os.path.join(self.dir, "mappings", safe + ".json")

    def mappings(self, library_key):
        p = self._mpath(library_key)
        return json.load(open(p)) if os.path.exists(p) else {}

    def remember(self, library_key, signature, decision):
        p = self._mpath(library_key)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        m = self.mappings(library_key)
        decision = dict(decision, saved=time.strftime("%Y-%m-%d"))
        m[signature] = decision
        tmp = p + ".tmp"
        json.dump(m, open(tmp, "w"), indent=1)
        os.replace(tmp, p)
        return decision


def signature(item):
    """Wording key for learned mappings: lead-in + sub-heading + item text + unit, normalised.
    Quantities and refs are excluded so the same wording on another tender finds the mapping."""
    lead = (item.get("leadin") or "").split(" | ")[-1]
    t = " ".join(x for x in [lead, item.get("sub"), item.get("resolved") or item.get("text")] if x)
    t = re.sub(r"[^a-z0-9.]+", " ", t.lower())
    t = re.sub(r"\s+", " ", t).strip()
    return f"{item.get('unit')}|{t}"

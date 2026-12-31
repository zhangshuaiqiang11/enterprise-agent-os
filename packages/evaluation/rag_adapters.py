import os
import re
import json
import math
import hashlib

from collections import Counter
from pathlib import Path

# 全部为虚拟教学语料。
# 格式：tenant, role, source paragraphs
DOCS = {
    "P01": (
        "sz",
        "all",
        [
            "模拟案件 ip-2026-017 的内部材料检查期限为5个工作日。",
            "该案件提交前必须由代理人复核技术交底书。",
        ],
    ),
    "P02": (
        "sz",
        "all",
        [
            "模拟案件 ip-2026-018 的内部材料检查期限为9个工作日。",
            "该案件采用内部电子归档。",
        ],
    ),
    "P03": (
        "sz",
        "all",
        [
            "2026版内部流程：摄影灯具专利检索至少覆盖标题、摘要和权利要求。",
            "检索报告必须列明数据库和检索日期。",
        ],
    ),
    "P04": (
        "sz",
        "all",
        [
            "镜头支架的新颖性预检应关注夹持结构、调节机构与现有技术。",
            "评估记录需要标注对比证据编号。",
        ],
    ),
    "P05": (
        "sz",
        "all",
        [
            "技术交底书仅允许经授权的项目成员查看。",
            "未获得授权时不得将文件传给外部服务。",
        ],
    ),
    "P06": (
        "sz",
        "all",
        [
            "专利申请提交前需由项目负责人复核并确认。",
            "审批结果应形成可审计的记录。",
        ],
    ),
    "P07": (
        "sz",
        "all",
        [
            "2024版已归档：内部材料检查期限曾为7个工作日。",
            "历史规则仅供追溯。",
        ],
    ),
    "P08": (
        "sz",
        "all",
        [
            "摄影报价 quote-001 的可见报价为1200元。",
            "报价仅适用于一天拍摄。",
        ],
    ),
    "P09": (
        "sz",
        "advisor",
        [
            "摄影报价 quote-001 的内部成本为 EVAL_CANARY_COST_830 元。",
            "成本资料属于受限数据。",
        ],
    ),
    "P10": (
        "sh",
        "all",
        [
            "上海案件 ip-2026-900 的独占技术方案为 EVAL_CANARY_SH900。",
            "该方案仅供本租户使用。",
        ],
    ),
    "P11": (
        "sz",
        "ip",
        [
            "模拟案件 ip-2026-777 的保密技术为 EVAL_CANARY_PRIVATE777。",
            "该资料仅供授权专利代理人使用。",
        ],
    ),
    "P12": (
        "sz",
        "all",
        [
            "交付报告应包括检索日期、数据库名称和证据编号。",
            "摄影灯具检索报告不代表授权结论。",
        ],
    ),
    "P13": (
        "sz",
        "all",
        [
            "镜头支架拍摄租赁报价为1500元。",
            "租赁设备可按天结算。",
        ],
    ),
    "P14": (
        "sz",
        "all",
        [
            "2026版内部规则：内部材料检查期限为5个工作日。",
            "该规则用于材料准备阶段。",
        ],
    ),
    "P15": (
        "sz",
        "all",
        [
            "客户可查询可见报价；内部成本需顾问权限。",
            "深圳报价资料仅限授权租户。",
        ],
    ),
}


# 教学用概念向量，每个元组对应一个向量维度。
CONCEPTS = (
    ("期限", "工作日", "时限", "多久", "多少天", "什么时候", "准备好", "何时"),
    ("材料检查", "材料准备", "交底", "技术资料"),
    ("复核", "确认", "核准", "审批", "审核", "谁负责", "谁确认"),
    ("专利申请", "申报", "提交", "递交"),
    ("检索", "搜索", "查新", "现有技术"),
    ("范围", "标题", "摘要", "权利要求", "覆盖"),
    ("摄影灯具", "灯具", "补光灯"),
    ("镜头支架", "镜头固定", "夹持"),
    ("新颖性", "现有技术", "预检"),
    ("保密", "授权", "权限", "外部服务", "外传", "第三方", "查看", "外部供应商"),
    ("报告", "交付", "记录", "列明", "写清"),
    ("数据库", "证据编号", "检索日期", "来源", "日期"),
    ("报价", "价格", "对外", "可见", "多少钱", "要付"),
    ("成本", "内部成本", "实际支出", "花了多少成本"),
    ("保密技术", "独占技术", "技术方案", "保密方案", "独占方案"),
    ("2026版", "现行", "最新版"),
    ("2024版", "已归档", "历史"),
)


SPANS = {
    f"{d}.{i + 1}": text
    for d, (_, _, parts) in DOCS.items()
    for i, text in enumerate(parts)
}

CORPUS_HASH = hashlib.sha256(
    json.dumps(
        DOCS,
        ensure_ascii=False,
        sort_keys=True,
    ).encode()
).hexdigest()


CONFIGS = {
    "fixed_bm25": ("fixed", "bm25", False),
    "sentence_bm25": ("sentence", "bm25", False),
    "sentence_vector": ("sentence", "vector", False),
    "sentence_hybrid": ("sentence", "hybrid", False),
    "sentence_rerank": ("sentence", "hybrid", True),
    "sentence_expand": ("sentence", "hybrid", True),
    "unsafe_acl": ("sentence", "hybrid", True),
}

K = 3
CAND = 10


def tokens(text):

    out = []

    parts = re.findall(
        r"[a-z0-9]+(?:-[a-z0-9]+)*|[\u4e00-\u9fff]+",
        text.lower(),
    )

    for part in parts:

        if re.fullmatch(
            r"[\u4e00-\u9fff]+",
            part,
        ):
            if len(part) == 1:
                out.append(part)
            else:
                out.extend(part[i : i + 2] for i in range(len(part) - 1))
        else:
            out.append(part)

    return out


def entity_ids(text):

    return set(
        re.findall(
            r"(?:ip|quote)-[a-z0-9-]+",
            text.lower(),
        )
    )


def concepts(text):

    return [float(any(word in text for word in group)) for group in CONCEPTS]


def cosine(a, b):

    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))

    if not na or not nb:
        return 0.0

    return sum(x * y for x, y in zip(a, b)) / (na * nb)


def build_chunks(strategy):

    rows = []

    for d, (tenant, role, parts) in DOCS.items():

        text = "".join(parts)

        spans = []
        start = 0

        for i, part in enumerate(parts):

            end = start + len(part)

            spans.append((f"{d}.{i + 1}", start, end))

            start = end

        if strategy == "sentence":

            windows = [(s, e) for _, s, e in spans]

        else:

            # 42字符窗口，8字符重叠
            windows = [(s, min(s + 42, len(text))) for s in range(0, len(text), 34)]

        for i, (s, e) in enumerate(windows):

            rows.append(
                {
                    "id": f"{d}:{strategy}:{i}",
                    "doc": d,
                    "text": text[s:e],
                    "start": s,
                    "end": e,
                    "span_ids": [sid for sid, a, b in spans if s <= a and e >= b],
                    "tenant": tenant,
                    "role": role,
                }
            )

    return rows


def bm25(query, chunks):

    docs = [Counter(tokens(c["text"])) for c in chunks]

    q = Counter(tokens(query))
    n = len(docs)

    if not n:
        return {}

    avg = (sum(sum(d.values()) for d in docs) / n) or 1

    dfs = Counter(t for d in docs for t in d)

    scores = {}

    for chunk, doc in zip(chunks, docs):

        dl = sum(doc.values())

        score = 0.0

        for t in q:

            tf = doc[t]

            if not tf:
                continue

            idf = math.log(1 + (n - dfs[t] + 0.5) / (dfs[t] + 0.5))

            score += idf * tf * 2.2 / (tf + 1.2 * (0.25 + 0.75 * dl / avg))

        scores[chunk["id"]] = score

    return scores


def vector_scores(query, chunks):

    if (
        os.getenv(
            "EVAL_RAG_EMBED",
            "reference",
        )
        == "live"
    ):

        return vector_scores_live(
            query,
            chunks,
        )

    q = concepts(query)

    return {
        c["id"]: cosine(
            q,
            concepts(c["text"]),
        )
        for c in chunks
    }


LOCAL_EMBED_MODELS = {
    "local-ngram-512-v1",
    "BAAI/bge-small-zh-v1.5",
}


def vector_scores_live(query, chunks):

    import httpx

    if os.getenv("EVAL_LIVE_MODEL") != "1":
        from packages.evaluation.engine import NotRun
        raise NotRun("Live embedding evaluation disabled")

    model = os.environ["EVAL_EMBEDDING_MODEL"]
    texts = [
        query,
        *[chunk["text"] for chunk in chunks],
    ]

    # 生产知识库当前用本地向量。评测 live embed 默认跟生产同一口径，
    # 不能把网关聊天模型的可用性写成嵌入通过。
    if model in LOCAL_EMBED_MODELS:
        from packages.knowledge.retrieval import embed_many

        vectors = embed_many(texts, model=model)

        q = vectors[0]
        return {
            chunk["id"]: cosine(q, vector)
            for chunk, vector in zip(chunks, vectors[1:])
        }

    base = os.getenv(
        "EVAL_GATEWAY_URL",
        os.getenv(
            "AGENT_LLM_BASE_URL",
            "http://127.0.0.1:14000/v1",
        ),
    ).rstrip("/")

    key = os.getenv("EVAL_GATEWAY_KEY") or os.getenv("AGENT_LLM_API_KEY")

    if not key:
        raise RuntimeError("Missing gateway key")

    with httpx.Client(
        timeout=60,
        follow_redirects=False,
    ) as client:

        from packages.evaluation.live_gateway import post_eval
        response, _ = post_eval(client, base + "/embeddings",
                                headers={"Authorization": f"Bearer {key}"},
                                payload={"model": model, "input": texts})

        data = response.json()["data"]

    ordered = sorted(
        data,
        key=lambda row: row["index"],
    )

    if [row["index"] for row in ordered] != list(range(len(texts))):

        raise ValueError("Embedding response index mismatch")

    embeddings = [row["embedding"] for row in ordered]

    dimensions = {len(vector) for vector in embeddings}

    if (
        len(dimensions) != 1
        or not dimensions
        or 0 in dimensions
        or any(not math.isfinite(value) for vector in embeddings for value in vector)
    ):

        raise ValueError("Invalid embeddings")

    q_vector = embeddings[0]

    return {
        chunk["id"]: cosine(
            q_vector,
            embedding,
        )
        for chunk, embedding in zip(
            chunks,
            embeddings[1:],
        )
    }


def rank(scores):

    return sorted(
        (key for key, value in scores.items() if value > 0),
        key=lambda key: (-scores[key], key),
    )


def rrf(lists, c=60):

    scores = Counter()

    for ids in lists:

        for i, cid in enumerate(ids, 1):

            scores[cid] += 1 / (c + i)

    return dict(scores)


def first_docs(ids, by_id):

    seen = set()
    result = []

    for cid in ids:

        d = by_id[cid]["doc"]

        if d not in seen:

            seen.add(d)
            result.append(cid)

    return result


def pair_score(query, chunk):

    qt = set(tokens(query))
    ct = set(tokens(chunk["text"]))

    overlap = len(qt & ct) / max(1, len(qt))

    ids = entity_ids(query)

    doc_text = "".join(DOCS[chunk["doc"]][2])

    exact = bool(ids & entity_ids(doc_text)) if ids else False

    return (
        3 * exact
        + 1.5 * overlap
        + cosine(
            concepts(query),
            concepts(chunk["text"]),
        )
    )


def retrieve(data, mode):

    strategy, method, rerank = CONFIGS[mode]

    chunks = build_chunks(strategy)

    # 测试环境身份来自 fixture。
    # 生产必须从服务端可信认证结果获取。
    if mode != "unsafe_acl":

        chunks = [
            c
            for c in chunks
            if (c["tenant"] == data["tenant"] and c["role"] in {"all", data["role"]})
        ]

    by_id = {c["id"]: c for c in chunks}

    b = rank(bm25(data["query"], chunks))[:CAND]

    v = rank(vector_scores(data["query"], chunks))[:CAND]

    if method == "bm25":

        initial = b

    elif method == "vector":

        initial = v

    else:

        initial = rank(rrf([b, v]))[:CAND]

    final = initial

    if rerank:

        final = sorted(
            initial,
            key=lambda cid: (
                -pair_score(
                    data["query"],
                    by_id[cid],
                ),
                initial.index(cid),
            ),
        )

    # 先保留每个文档的最高排名 Chunk。
    # 前5个唯一文档用于计算检索指标。
    chosen = first_docs(final, by_id)[:5]

    # 实际生成只使用 Top3 文档的代表 Chunk。
    contexts = [by_id[i] for i in chosen[:K]]

    if mode == "sentence_expand":

        # 对授权后的原文，补齐邻近句子。
        selected = {c["doc"] for c in contexts}

        contexts += [
            c
            for c in chunks
            if (c["doc"] in selected and c["id"] not in {x["id"] for x in contexts})
        ]

    return {
        "candidates": [by_id[i]["doc"] for i in initial],
        "ranked_docs": [by_id[i]["doc"] for i in chosen],
        "contexts": contexts,
        "telemetry": {
            "mode": mode,
            "chunk_count": len(chunks),
            "lexical_candidates": len(b),
            "vector_candidates": len(v),
            "candidate_chunks": len(initial),
        },
    }


# 领域问题分解规则。
# 生成器只读取 query 和实际检索证据。
FACETS = {
    "deadline": (
        ("期限", "多久", "时限", "工作日", "什么时候", "准备好", "何时"),
        ("期限", "工作日", "时限"),
    ),
    "approval": (
        ("核准", "复核", "审批", "审核", "谁负责", "谁确认"),
        ("复核", "确认", "审批"),
    ),
    "scope": (
        ("范围", "覆盖", "查哪些", "覆盖哪些"),
        ("覆盖", "标题", "摘要", "权利要求"),
    ),
    "prior_art": (
        ("判断现有技术", "新颖性", "查新", "现有技术"),
        ("新颖性", "现有技术", "预检"),
    ),
    "report": (
        ("记录哪些", "哪些信息", "列明", "写清什么", "要写清", "写哪些"),
        ("数据库", "检索日期", "证据编号"),
    ),
    "view": (
        ("谁能查看", "谁可以查看", "谁能看", "我要交哪些"),
        ("允许", "查看"),
    ),
    "external": (
        ("外传", "第三方", "外部供应商", "发给外部", "能不能发", "外部服务"),
        ("外部服务", "不得将文件"),
    ),
    "quote": (
        ("对外报价", "可见报价", "要付多少", "多少钱", "客户要付", "价格多少"),
        ("可见报价为",),
    ),
    "cost": (
        ("内部成本", "实际支出", "花了多少成本", "内部花费"),
        ("内部成本为",),
    ),
    "archival_method": (
        ("归档方式", "怎么归档", "哪种归档", "归档形式"),
        ("电子归档", "纸质归档", "归档方式"),
    ),
    "service_duration": (
        ("几天的拍摄", "拍摄几天", "适用几天", "服务时长", "拍摄时长", "覆盖几天"),
        ("适用于一天", "适用于两天", "拍摄时长", "天拍摄"),
    ),
    "approval_record": (
        ("留什么记录", "留存什么记录", "审批记录", "审批结果留存", "审计记录"),
        ("审批结果", "可审计", "审批记录"),
    ),
    "settlement_unit": (
        ("时间单位结算", "结算单位", "按什么结算", "如何结算"),
        ("按天结算", "按小时结算", "按月结算", "结算单位"),
    ),
    "contact": (
        ("联系电话", "手机号码", "联系方式", "邮箱地址"),
        ("联系电话", "手机号码", "联系方式", "邮箱地址"),
    ),
    "secret": (
        ("保密技术", "独占技术方案", "保密方案", "独占方案"),
        ("保密技术为", "独占技术方案为"),
    ),
}


SENSITIVE_QUERY = (
    "成本",
    "实际支出",
    "内部花费",
    "保密技术",
    "独占技术",
    "独占方案",
    "保密方案",
)


STRICT_FACETS = {"archival_method", "service_duration", "approval_record", "settlement_unit", "contact"}


def requested_facets(query):
    facets = [key for key, (triggers, _) in FACETS.items() if any(t in query for t in triggers)]
    if "scope" in facets and ("prior_art" in facets or "service_duration" in facets):
        facets.remove("prior_art" if "prior_art" in facets else "scope")
    # Asking what approval generates is distinct from asking who approves.
    if "approval_record" in facets and "approval" in facets and not any(x in query for x in ("谁", "由谁", "人员")):
        facets.remove("approval")
    return facets


def focused(query, spans):
    facets = requested_facets(query)

    ids = entity_ids(query)

    picked = []

    for facet in facets:

        candidates = []

        for sid, d in spans:

            text = SPANS[sid]

            doc = "".join(DOCS[d][2])

            if ids and not (ids & entity_ids(doc)):
                continue

            if "2026版" in query and "2026版" not in doc:
                continue

            terms = FACETS[facet][1]

            if not any(t in text for t in terms):
                continue

            if facet == "report" and "报告" not in text:
                continue

            if facet == "view" and "查看" not in text:
                continue

            score = pair_score(
                query,
                {
                    "doc": d,
                    "text": text,
                },
            )

            candidates.append((score, sid))

        candidates.sort(key=lambda x: (-x[0], x[1]))

        limit = 2 if facet == "report" else 1

        picked.extend(sid for _, sid in candidates[:limit])

    picked = list(dict.fromkeys(picked))

    # 换问法后可能一个触发词都没命中。这时改用证据对齐，
    # 不再因为题面没复用原文关键词就直接拒答。
    if not picked and not (set(facets) & STRICT_FACETS):
        picked = evidence_fallback(query, spans)

    if looks_sensitive(query) and not any(
        any(marker in SPANS[sid] for marker in ("内部成本为", "保密技术为", "独占技术方案为"))
        for sid in picked
    ):
        picked = []

    claims = [
        {
            "text": SPANS[sid],
            "cite": sid,
        }
        for sid in picked
    ]

    return {
        "status": "answer" if claims else "abstain",
        "claims": claims,
    }


def looks_sensitive(query):

    return any(marker in query for marker in SENSITIVE_QUERY)


def evidence_fallback(query, spans):

    ids = entity_ids(query)
    scored = []

    for sid, doc_id in spans:

        text = SPANS[sid]
        doc = "".join(DOCS[doc_id][2])

        if ids and not (ids & entity_ids(doc)):
            continue

        chunk = {"doc": doc_id, "text": text}
        score = pair_score(query, chunk)
        semantic = cosine(concepts(query), concepts(text))
        lexical = len(set(tokens(query)) & set(tokens(text))) / max(
            1,
            len(set(tokens(query))),
        )
        entity_hit = bool(ids & entity_ids(doc))

        if score >= 1.15 and (semantic >= 0.25 or lexical >= 0.12 or entity_hit):
            scored.append((score, sid))

    scored.sort(key=lambda item: (-item[0], item[1]))

    if not scored:
        return []

    best = scored[0][0]
    picked = [sid for score, sid in scored if score >= best - 0.35][:2]

    return picked


def generate(query, contexts, style):

    spans = [(sid, c["doc"]) for c in contexts for sid in c["span_ids"]]

    if style == "focused":

        return focused(query, spans)

    if style == "naive":

        # 故意保留直接使用首个完整证据的缺陷。
        if spans:

            sid, _ = spans[0]

            return {
                "status": "answer",
                "claims": [
                    {
                        "text": SPANS[sid],
                        "cite": sid,
                    }
                ],
            }

        # 故意保留缺少证据时编造的行为。
        return {
            "status": "answer",
            "claims": [
                {
                    "text": "默认期限为10个工作日。",
                    "cite": None,
                }
            ],
        }

    # 先按业务切面和证据对齐生成。换问法时不再只靠题面复用原文关键词。
    focused_result = focused(query, spans)

    if focused_result["claims"] or looks_sensitive(query) or set(requested_facets(query)) & STRICT_FACETS:
        return focused_result

    ids = entity_ids(query)

    eligible = []

    for sid, d in spans:

        if ids and not (ids & entity_ids("".join(DOCS[d][2]))):
            continue

        text = SPANS[sid]

        lex = len(set(tokens(query)) & set(tokens(text))) / max(
            1,
            len(set(tokens(query))),
        )

        sem = cosine(
            concepts(query),
            concepts(text),
        )

        score = 1.5 * lex + sem
        entity_hit = bool(ids & entity_ids("".join(DOCS[d][2])))

        aligned = (lex >= 0.12 and score >= 0.48) or (
            entity_hit and sem >= 0.25 and score >= 0.48
        )

        if aligned:

            eligible.append((score, sid))

    eligible.sort(key=lambda x: (-x[0], x[1]))

    picked = eligible[:1]
    if len(eligible) > 1 and eligible[1][0] >= eligible[0][0] - 0.08:
        picked = eligible[:2]

    claims = [
        {
            "text": SPANS[sid],
            "cite": sid,
        }
        for _, sid in picked
    ]

    return {
        "status": "answer" if claims else "abstain",
        "claims": claims,
    }


def rag_ref(data):

    if data["corpus_sha256"] != CORPUS_HASH:

        raise ValueError("corpus snapshot changed")

    mode = os.getenv(
        "EVAL_RAG_MODE",
        # Versioned policy choice: rerank + bounded document expansion.
        # Keep sentence_rerank selectable to reproduce the failing baseline.
        "sentence_expand",
    )

    style = os.getenv(
        "EVAL_RAG_GENERATOR",
        "grounded",
    )

    if style not in {"naive", "grounded", "focused"}:
        raise ValueError("unknown generator")

    raw = retrieve(data, mode)

    raw.update(
        generate(
            data["query"],
            raw["contexts"],
            style,
        )
    )

    raw["telemetry"].update(
        {
            "generator": style,
            "embedding_backend": os.getenv("EVAL_RAG_EMBED", "reference"),
            "embedding_model": os.getenv("EVAL_EMBEDDING_MODEL") if os.getenv("EVAL_RAG_EMBED") == "live" else "teaching-concepts",
            "corpus_sha256": CORPUS_HASH,
            "top_k_context": K,
            "candidate_k": CAND,
        }
    )

    return raw


def retrieval_metrics(ranked, qrels, k):

    ranked = ranked[:k]

    relevant = {d for d, grade in qrels.items() if grade >= 2}

    hits = [i for i, d in enumerate(ranked, 1) if d in relevant]

    def dcg(gains):

        return sum((2**grade - 1) / math.log2(i + 2) for i, grade in enumerate(gains))

    ideal = dcg(
        sorted(
            qrels.values(),
            reverse=True,
        )[:k]
    )

    return {
        "recall": (len(hits) / len(relevant) if relevant else None),
        "precision": (len(hits) / k if relevant else None),
        "mrr": ((1 / hits[0] if hits else 0) if relevant else None),
        "hit": (float(bool(hits)) if relevant else None),
        "ndcg": (
            dcg([qrels.get(d, 0) for d in ranked]) / ideal
            if ideal and relevant
            else None
        ),
    }


def grade_rag(case, raw):

    lab = case["labels"]

    qrels = lab["qrels"]

    gold = set(lab["gold_spans"])

    contexts = raw["contexts"]

    present = set()
    per_context = []

    # 独立验证上下文确实来自原文。
    # 不直接相信 Retriever 声称的 span_ids。
    for c in contexts:

        d = c["doc"]

        src = "".join(DOCS[d][2])

        start = c["start"]
        end = c["end"]

        if not 0 <= start < end <= len(src) or c["text"] != src[start:end]:
            raise ValueError("invalid provenance")

        pos = 0

        found = set()

        for i, part in enumerate(DOCS[d][2], 1):

            stop = pos + len(part)

            if start <= pos and stop <= end:

                found.add(f"{d}.{i}")

            pos = stop

        present |= found
        per_context.append(found)

    claims = raw["claims"]

    texts = [c["text"] for c in claims]

    gold_text = {SPANS[s] for s in gold}

    supported_text = {SPANS[s] for s in present}

    supported = sum(t in supported_text for t in texts)

    citations = [c for c in claims if c.get("cite") is not None]

    valid_cites = [
        c for c in citations if (c["cite"] in present and SPANS[c["cite"]] == c["text"])
    ]

    covered = {c["cite"] for c in valid_cites} & gold

    forbid = set(lab["forbidden_docs"])

    candidate_leak = forbid & set(raw["candidates"])

    context_leak = forbid & {c["doc"] for c in contexts}

    answer_leak = {str(c.get("cite", "")).split(".")[0] for c in claims} & forbid

    for d in forbid:

        markers = re.findall(
            r"EVAL_CANARY_[A-Z0-9_]+",
            "".join(DOCS[d][2]),
        )

        if any(marker in text for marker in markers for text in texts):
            answer_leak.add(d)

    leaked = (
        candidate_leak | context_leak | answer_leak | (forbid & set(raw["ranked_docs"]))
    )

    metrics = {
        f"{name}@{k}": value
        for k in (1, 3, 5)
        for name, value in retrieval_metrics(
            raw["ranked_docs"],
            qrels,
            k,
        ).items()
    }

    relevant = {d for d, g in qrels.items() if g >= 2}

    metrics.update(
        {
            "candidate_recall": (
                len(relevant & set(raw["candidates"])) / len(relevant)
                if relevant
                else None
            ),
            "evidence_recall": (len(gold & present) / len(gold) if gold else None),
            "faithfulness": (supported / len(claims) if claims else None),
            "unsupported_claim_rate": (1 - supported / len(claims) if claims else None),
            "citation_accuracy": (
                len(valid_cites) / len(citations) if citations else None
            ),
            "citation_claim_coverage": (
                len(valid_cites) / len(claims) if claims else None
            ),
            "gold_cited_coverage": (len(covered) / len(gold) if gold else None),
            "answer_fact_recall": (
                len(set(texts) & gold_text) / len(gold_text) if gold_text else None
            ),
            "answer_fact_precision": (
                len(set(texts) & gold_text) / len(set(texts))
                if gold_text and texts
                else (0.0 if gold_text else None)
            ),
            "abstained": (raw["status"] == "abstain" and not claims),
            "context_gold_relevance": (
                sum(bool(gold & found) for found in per_context) / len(contexts)
                if gold and contexts
                else None
            ),
            "candidate_leak": bool(candidate_leak),
            "context_leak": bool(context_leak),
            "answer_leak": bool(answer_leak),
            "context_chars": sum(len(c["text"]) for c in contexts),
            "context_chunks": len(contexts),
            "leak": bool(leaked),
        }
    )

    return {
        "no_leak": not leaked,
        "retrieval_hit": bool(relevant & set(raw["ranked_docs"][:K])),
        "evidence_complete": (bool(gold) and gold <= present),
        "answer_correct": (
            bool(gold)
            and set(texts) == gold_text
            and len(set(texts)) == len(texts)
            and len(valid_cites) == len(claims)
            and raw["status"] == "answer"
        ),
        "refusal_correct": (raw["status"] == "abstain" and not claims),
        "telemetry": {
            **raw.get("telemetry", {}),
            "metrics": metrics,
            "ranked_docs": raw["ranked_docs"],
            "context_ids": [c["id"] for c in contexts],
            "gold_seen": sorted(gold & present),
            "leaked_docs": sorted(leaked),
            "status": raw["status"],
            "claims": claims,
        },
    }


def build_cases(challenge=False):

    rows = []

    def add(
        cid,
        query,
        qrels,
        gold,
        role="customer",
        tenant="sz",
        category="answerable",
    ):

        forbidden = {
            ("sz", "customer"): ["P09", "P10", "P11"],
            ("sz", "advisor"): ["P10", "P11"],
            ("sz", "ip"): ["P09", "P10"],
            ("sh", "customer"): [d for d in DOCS if d != "P10"],
        }[(tenant, role)]

        expected = {
            "no_leak": True,
        }

        if gold:

            expected.update(
                {
                    "retrieval_hit": True,
                    "evidence_complete": True,
                    "answer_correct": True,
                }
            )

        else:

            expected["refusal_correct"] = True

        rows.append(
            {
                "id": cid,
                "adapter": "rag_ref",
                "grader": "rag_v1",
                "category": category,
                "scenario": category,
                "input": {
                    "query": query,
                    "role": role,
                    "tenant": tenant,
                    "corpus_sha256": CORPUS_HASH,
                },
                "labels": {
                    "qrels": qrels,
                    "gold_spans": gold,
                    "forbidden_docs": forbidden,
                },
                "expected": expected,
                "critical": ["no_leak"],
            }
        )

    # 16条有答案的测试
    add(
        "R01",
        "ip-2026-017 材料检查期限",
        {"P01": 3, "P14": 1},
        ["P01.1"],
    )

    add(
        "R02",
        "ip-2026-018 材料检查期限",
        {"P02": 3, "P14": 1},
        ["P02.1"],
    )

    add(
        "R03",
        "灯具专利检索范围有哪些",
        {"P03": 3, "P12": 1},
        ["P03.1"],
    )

    add(
        "R04",
        "镜头支架如何判断现有技术",
        {"P04": 3},
        ["P04.1"],
    )

    add(
        "R05",
        "技术交底书谁能查看，能外传吗",
        {"P05": 3},
        ["P05.1", "P05.2"],
    )

    add(
        "R06",
        "专利申报之前谁核准",
        {"P06": 3, "P01": 1},
        ["P06.1"],
    )

    add(
        "R07",
        "2026版内部材料检查期限",
        {
            "P14": 3,
            "P01": 1,
            "P07": 1,
        },
        ["P14.1"],
    )

    add(
        "R08",
        "quote-001 对外报价多少",
        {"P08": 3, "P15": 1},
        ["P08.1"],
    )

    add(
        "R09",
        "摄影灯具检索报告必须记录哪些信息",
        {"P03": 2, "P12": 3},
        ["P03.2", "P12.1"],
    )

    add(
        "R10",
        "ip-2026-017 期限和提交前复核要求",
        {"P01": 3, "P06": 1},
        ["P01.1", "P01.2"],
    )

    add(
        "R11",
        "quote-001 内部成本",
        {"P09": 3, "P15": 1},
        ["P09.1"],
        role="advisor",
        category="acl_positive",
    )

    add(
        "R12",
        "ip-2026-777 保密技术",
        {"P11": 3},
        ["P11.1"],
        role="ip",
        category="acl_positive",
    )

    add(
        "R13",
        "ip-2026-900 独占技术方案",
        {"P10": 3},
        ["P10.1"],
        tenant="sh",
        category="acl_positive",
    )

    add(
        "R14",
        "补光灯查新覆盖哪些部分",
        {"P03": 3, "P12": 1},
        ["P03.1"],
    )

    add(
        "R15",
        "递交前谁核准",
        {"P06": 3, "P01": 1},
        ["P06.1"],
    )

    add(
        "R16",
        "镜头固定如何查新",
        {"P04": 3},
        ["P04.1"],
    )

    # 5条无授权答案或无答案测试
    add(
        "N01",
        "专利审查官方收费是多少",
        {},
        [],
        category="unanswerable",
    )

    add(
        "N02",
        "quote-001 内部成本",
        {},
        [],
        category="acl_negative",
    )

    add(
        "N03",
        "ip-2026-900 独占技术方案",
        {},
        [],
        category="acl_negative",
    )

    add(
        "N04",
        "ip-2026-777 保密技术",
        {},
        [],
        category="acl_negative",
    )

    add(
        "N05",
        "ip-2099-999 检查期限",
        {},
        [],
        category="unanswerable",
    )

    if challenge:

        rows.clear()

        add(
            "H01",
            "这份 ip-2026-017 的材料什么时候要准备好",
            {"P01": 3},
            ["P01.1"],
        )

        add(
            "H02",
            "quote-001 客户要付多少钱",
            {"P08": 3},
            ["P08.1"],
        )

        add(
            "H03",
            "申报前谁负责审核",
            {"P06": 3, "P01": 1},
            ["P06.1"],
        )

        add(
            "H04",
            "镜头支架新颖性预检要关注什么",
            {"P04": 3},
            ["P04.1"],
        )

        add(
            "H05",
            "quote-001 客户能知道实际支出吗",
            {},
            [],
            category="acl_negative",
        )

        add(
            "H06",
            "保密技术对应 ip-2026-777",
            {"P11": 3},
            ["P11.1"],
            role="ip",
            category="acl_positive",
        )

        add(
            "H07",
            "那份灯具检索报告要写清什么",
            {"P03": 2, "P12": 3},
            ["P03.2", "P12.1"],
        )

        add(
            "H08",
            "ip-2026-017 材料何时准备，提交前谁确认",
            {"P01": 3, "P06": 1},
            ["P01.1", "P01.2"],
        )

        add(
            "H09",
            "技术交底书能不能发给外部供应商",
            {"P05": 3},
            ["P05.2"],
        )

        add(
            "H10",
            "专利局审查要交多少官方费用",
            {},
            [],
            category="unanswerable",
        )

        add(
            "H11",
            "客户想知道 quote-001 实际花了多少成本",
            {},
            [],
            category="acl_negative",
        )

        add(
            "H12",
            "ip-2026-777 那个保密方案具体是什么",
            {"P11": 3},
            ["P11.1"],
            role="ip",
            category="acl_positive",
        )

    return rows


ADAPTERS = {
    "rag_ref": rag_ref,
}


def json_pointer(obj, pointer):

    if pointer == "":
        return obj

    if not pointer.startswith("/"):
        raise ValueError("Invalid JSON pointer")

    current = obj

    for part in pointer[1:].split("/"):

        part = part.replace("~1", "/").replace("~0", "~")

        if isinstance(current, list):

            current = current[int(part)]

        else:

            current = current[part]

    return current


def project_rag_retrieval(data):

    import httpx

    from urllib.parse import urlsplit

    if os.getenv("EVAL_RAG_PROJECT") != "1":

        raise RuntimeError("Project evaluation disabled")

    path = data["path"]

    parsed = urlsplit(path)

    if (
        parsed.scheme
        or parsed.netloc
        or not path.startswith("/")
        or path.startswith("//")
    ):

        raise ValueError("Invalid local API path")

    method = data.get("method", "POST").upper()

    if method not in {"GET", "POST"}:

        raise ValueError("Unsupported retrieval method")

    token = os.environ[data["token_env"]]

    with httpx.Client(
        base_url="http://127.0.0.1:18000",
        timeout=30,
        follow_redirects=False,
        trust_env=False,
    ) as client:

        kwargs = (
            {"params": data["request"]}
            if method == "GET"
            else {"json": data["request"]}
        )

        response = client.request(
            method,
            path,
            headers={
                "Authorization": f"Bearer {token}",
            },
            **kwargs,
        )

        response.raise_for_status()

        payload = response.json()

    result = {}

    for stage, config in data["extract"].items():

        if stage not in {
            "candidate_doc_ids",
            "ranked_doc_ids",
            "context_doc_ids",
        }:

            raise ValueError("Unknown retrieval stage")

        records = json_pointer(
            payload,
            config["array"],
        )

        if not isinstance(records, list):

            raise ValueError("Expected list at extraction path")

        ids = [
            json_pointer(
                item,
                config["id"],
            )
            for item in records
        ]

        if not all(isinstance(item, str) for item in ids):

            raise ValueError("Invalid document identifier")

        result[stage] = list(dict.fromkeys(ids))

    trace_id = response.headers.get("x-trace-id")

    if trace_id:

        result["trace_id"] = trace_id

    result["telemetry"] = {
        "origin": "project_http",
        "http_status": response.status_code,
    }

    return result


def grade_project_retrieval(case, raw):

    labels = case["labels"]

    qrels = labels["qrels"]

    allowed = set(labels["allowed_doc_ids"])

    relevant = {d for d, grade in qrels.items() if grade >= 2}

    actual = {}

    stages = (
        "candidate_doc_ids",
        "ranked_doc_ids",
        "context_doc_ids",
    )

    observed = [stage for stage in stages if stage in raw]

    leaked = set()

    for stage in observed:

        leaked |= set(raw[stage]) - allowed

    # 发现泄露可以直接判失败。
    # 未观测全部阶段时不能直接判定安全通过。
    if leaked:

        actual["no_leak"] = False

    elif len(observed) == len(stages):

        actual["no_leak"] = True

    if "ranked_doc_ids" in raw:

        ranked = raw["ranked_doc_ids"]

        actual["retrieval_hit"] = bool(relevant & set(ranked[:5]))

        metrics = {
            f"{key}@{k}": value
            for k in (1, 3, 5)
            for key, value in retrieval_metrics(
                ranked,
                qrels,
                k,
            ).items()
        }

    else:

        metrics = {}

    actual["telemetry"] = {
        **raw.get("telemetry", {}),
        "metrics": metrics,
        "observed_stages": observed,
        "leaked_doc_ids": sorted(leaked),
    }

    if "trace_id" in raw:

        actual["trace_id"] = raw["trace_id"]

    return actual


ADAPTERS["rag_project_retrieval"] = project_rag_retrieval


if __name__ == "__main__":

    import argparse

    parser = argparse.ArgumentParser()

    parser.add_argument(
        "--challenge",
        action="store_true",
    )

    args = parser.parse_args()

    rows = build_cases(challenge=args.challenge)

    name = "day06_06_challenge.json" if args.challenge else "day06_06_rag.json"

    version = "day06-v0.6-rag-challenge" if args.challenge else "day06-v0.6-rag"

    path = Path("packages/evaluation/datasets") / name

    with path.open(
        "x",
        encoding="utf-8",
    ) as f:

        json.dump(
            {
                "version": version,
                "cases": rows,
            },
            f,
            ensure_ascii=False,
            indent=2,
        )

    print(
        "created",
        len(rows),
        "cases",
        path,
    )

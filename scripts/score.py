#!/usr/bin/env python3
"""根据 JSON 计算可复核的岗位匹配分。

用法: score.py 输入.json [--strict]

输入格式见 examples/score-input.json。顶层必须包含 requirements 数组；交付前应提供
jd_requirements 数组（每条 JD 原子要求含唯一 id、text）。每个要求必须包含:
  requirement  去重后的要求
  source       覆盖的 JD 原文（合并项用 " / " 分隔多段原文）
  evidence     原简历中的具体证据，或"未见证据/待确认"
  priority     core(权重2) | general(权重1) | bonus(权重0.5，加分项)
  status       match(1) | partial(0.5) | unknown(0，材料未证明)
               | not_met(0，证据表明不满足) | na(不适用，不计入分母)
  required     JD 是否明确列为必备/硬性条件（bool）
  jd_ids       所覆盖的 jd_requirements id（提供 jd_requirements 时必填）
  na_reason    仅 status=na 时必填的排除理由

可选顶层字段 confirmed_distinct：人工确认“表述相近但语义独立”的成对要求，每项含
  {"requirements": ["要求A", "要求B"], "reason": "非重复理由"}，用于合法近似项通过 --strict。

匹配分 = 100 × 加权得分 ÷ 权重总和，四舍五入为整数（0.5 进位）。
--strict: 存在未确认的近似重复提醒、缺少 JD 覆盖清单或 JD 要求未被覆盖时返回非零退出码。
"""
import json
import re
import sys
import unicodedata
from difflib import SequenceMatcher
from fractions import Fraction
from pathlib import Path

WEIGHTS = {'core': Fraction(2), 'general': Fraction(1), 'bonus': Fraction(1, 2)}
VALUES = {
    'match': Fraction(1), 'partial': Fraction(1, 2), 'unknown': Fraction(0),
    'not_met': Fraction(0), 'na': None,
}
TEXT_FIELDS = ('requirement', 'source', 'evidence')
_CJK_RE = re.compile(r'[\u2e80-\u9fff\uf900-\ufaff\U00020000-\U0003ffff]')
_TECH_CHAR_RE = re.compile(r'[a-z0-9+#]')


def _normalize(text):
    # 保留 + # . / - 等技术符号，避免 C、C++、C# 被误判为同一要求；
    # 只消除全半角、大小写和空白差异。
    return ''.join(c for c in unicodedata.normalize('NFKC', text).casefold() if not c.isspace())


def _effective_len(text):
    """中文/CJK 字符按 2 计、其余字符按 1 计，避免中文短要求漏检近似重复。"""
    return sum(2 if _CJK_RE.match(c) else 1 for c in text)


def _is_clean_substring(short, full):
    """判断 short 是否作为完整片段出现在 full 中（不截断连续的英文/技术词）。"""
    if len(short) >= len(full):
        return False
    start = 0
    while True:
        pos = full.find(short, start)
        if pos == -1:
            return False
        end = pos + len(short)
        left_split = (pos > 0 and _TECH_CHAR_RE.match(short[0])
                      and _TECH_CHAR_RE.match(full[pos - 1]))
        right_split = (end < len(full) and _TECH_CHAR_RE.match(short[-1])
                       and _TECH_CHAR_RE.match(full[end]))
        if not left_split and not right_split:
            return True
        start = pos + 1


def _is_similar(a, b):
    if min(_effective_len(a), _effective_len(b)) < 12:
        return False
    return (SequenceMatcher(None, a, b).ratio() >= 0.8
            or _is_clean_substring(a, b)
            or _is_clean_substring(b, a))


def _check_item(index, item):
    if not isinstance(item, dict):
        raise ValueError(f'第 {index} 项必须是对象')
    for field in TEXT_FIELDS:
        value = item.get(field)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f'第 {index} 项必须填写 {field}（要求、JD 原文来源与证据均不可为空）')
    priority, status, required = item.get('priority'), item.get('status'), item.get('required')
    if priority not in WEIGHTS or status not in VALUES or not isinstance(required, bool):
        raise ValueError(f'第 {index} 项的 priority、status 或 required 无效')
    if required and priority == 'bonus':
        raise ValueError(f'第 {index} 项：加分项不能同时是必备项')
    if required and status == 'na':
        raise ValueError(f'第 {index} 项：必备项不能标记为 na，请改为 unknown 或其他状态')
    if status == 'na':
        reason = item.get('na_reason')
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError(f'第 {index} 项：标记 na 时必须填写 na_reason（排除理由）')


def _check_jd_requirements(data):
    if 'jd_requirements' not in data:
        return None
    raw = data['jd_requirements']
    if not isinstance(raw, list) or not raw:
        raise ValueError('jd_requirements 必须是非空数组')
    result = {}
    for index, entry in enumerate(raw, 1):
        if not isinstance(entry, dict):
            raise ValueError(f'jd_requirements 第 {index} 项必须是对象')
        jid, text = entry.get('id'), entry.get('text')
        if not isinstance(jid, str) or not jid.strip():
            raise ValueError(f'jd_requirements 第 {index} 项必须填写 id')
        if not isinstance(text, str) or not text.strip():
            raise ValueError(f'jd_requirements 第 {index} 项必须填写 text')
        jid = jid.strip()
        if jid in result:
            raise ValueError(f'jd_requirements 中的 id 重复: {jid}')
        result[jid] = text.strip()
    return result


def _check_jd_ids(index, item, jd_items):
    """返回评分项覆盖的 JD id；未提供 jd_requirements 时允许省略。"""
    raw = item.get('jd_ids')
    if jd_items is None:
        if raw is not None:
            raise ValueError(f'第 {index} 项填写了 jd_ids，但缺少顶层 jd_requirements')
        return []
    if not isinstance(raw, list) or not raw or any(
            not isinstance(jid, str) or not jid.strip() for jid in raw):
        raise ValueError(f'第 {index} 项必须用 jd_ids 列出所覆盖的 JD 要求 id（非空字符串数组）')
    result = []
    for jid in (jid.strip() for jid in raw):
        if jid in result:
            raise ValueError(f'第 {index} 项的 jd_ids 重复引用 {jid}')
        if jid not in jd_items:
            raise ValueError(f'第 {index} 项的 jd_ids 引用了不存在的 JD 要求: {jid}')
        result.append(jid)
    return result


def _check_confirmed_distinct(data, seen):
    """校验顶层 confirmed_distinct，返回 {frozenset((norm_a, norm_b)): entry}。"""
    if 'confirmed_distinct' not in data:
        return {}, []
    raw = data['confirmed_distinct']
    if not isinstance(raw, list):
        raise ValueError('confirmed_distinct 必须是数组')
    by_pair, records = {}, []
    for index, entry in enumerate(raw, 1):
        if not isinstance(entry, dict):
            raise ValueError(f'confirmed_distinct 第 {index} 项必须是对象')
        pair = entry.get('requirements')
        reason = entry.get('reason')
        if (not isinstance(pair, list) or len(pair) != 2
                or any(not isinstance(r, str) or not r.strip() for r in pair)):
            raise ValueError(f'confirmed_distinct 第 {index} 项的 requirements 必须是包含两条要求文本的数组')
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError(f'confirmed_distinct 第 {index} 项必须填写 reason（非重复理由）')
        norm_a, norm_b = _normalize(pair[0]), _normalize(pair[1])
        if norm_a == norm_b:
            raise ValueError(f'confirmed_distinct 第 {index} 项的两条要求相同')
        for req_text, norm in zip(pair, (norm_a, norm_b)):
            if norm not in seen:
                raise ValueError(f'confirmed_distinct 第 {index} 项引用了不存在的要求: {req_text}')
        key = frozenset((norm_a, norm_b))
        if key in by_pair:
            raise ValueError(f'confirmed_distinct 第 {index} 项重复声明了同一对要求')
        record = {'requirements': [pair[0].strip(), pair[1].strip()], 'reason': reason.strip()}
        by_pair[key] = record
        records.append(record)
    return by_pair, records


def score(data):
    items = data.get('requirements') if isinstance(data, dict) else None
    if not isinstance(items, list) or not items:
        raise ValueError('requirements 必须是非空数组')
    jd_items = _check_jd_requirements(data)
    jd_covers = {}
    total = points = Fraction(0)
    details, evidence_gaps, not_met_gaps, seen, similar_pairs = [], [], [], {}, []
    for index, item in enumerate(items, 1):
        _check_item(index, item)
        normalized = _normalize(item['requirement'])
        if not any(c.isalnum() for c in normalized):
            raise ValueError(f'第 {index} 项要求没有有效文字')
        if normalized in seen:
            raise ValueError(f'第 {index} 项与第 {seen[normalized]} 项要求重复，请合并后重算')
        for previous, number in seen.items():
            if _is_similar(previous, normalized):
                similar_pairs.append((number, index, previous, normalized))
        seen[normalized] = index
        jd_ids = _check_jd_ids(index, item, jd_items)
        for jid in jd_ids:
            if jid in jd_covers:
                raise ValueError(
                    f'JD 要求 {jid} 被第 {jd_covers[jid]} 项和第 {index} 项重复映射，'
                    '请合并相关评分项，或在 jd_requirements 中拆成两条独立要求')
            jd_covers[jid] = index
        weight, value = WEIGHTS[item['priority']], VALUES[item['status']]
        if value is None:  # na：不计入分母
            details.append({**item, 'weight': 0, 'evidence_score': None, 'weighted_score': 0})
            continue
        total += weight
        points += weight * value
        detail = {**item, 'weight': float(weight), 'evidence_score': float(value),
                  'weighted_score': float(weight * value)}
        details.append(detail)
        if item['required'] and item['status'] != 'match':
            if item['status'] == 'not_met':
                not_met_gaps.append(detail)
            else:
                evidence_gaps.append(detail)
    if total == 0:
        raise ValueError('没有可计分的要求（全部为 na），无法计算分数')
    confirmed_map, confirmed_records = _check_confirmed_distinct(data, seen)
    warnings = [
        f'第 {number} 项与第 {index} 项表述相近，请检查是否语义重复（若确认独立，可在 confirmed_distinct 中登记理由）'
        for number, index, previous, normalized in similar_pairs
        if frozenset((previous, normalized)) not in confirmed_map
    ]
    rounded = int((points * 100 / total + Fraction(1, 2)) // 1)
    counts = {s: sum(1 for d in details if d['status'] == s) for s in VALUES}
    if jd_items is None:
        coverage = {'provided': False, 'total': 0, 'covered': 0, 'uncovered': []}
    else:
        uncovered = [{'id': jid, 'text': text} for jid, text in jd_items.items()
                     if jid not in jd_covers]
        coverage = {
            'provided': True,
            'total': len(jd_items),
            'covered': len(jd_items) - len(uncovered),
            'uncovered': uncovered,
        }
    return {'score': rounded, 'weighted_score': float(points), 'total_weight': float(total),
            'status_counts': counts,
            'hard_requirement_unmet': bool(evidence_gaps or not_met_gaps),
            'requirements': details, 'required_evidence_gaps': evidence_gaps,
            'required_not_met': not_met_gaps, 'duplicate_warnings': warnings,
            'confirmed_distinct': confirmed_records,
            'jd_coverage': coverage}


def main(argv):
    args = [a for a in argv[1:] if a != '--strict']
    strict = len(args) != len(argv) - 1
    if len(args) != 1:
        print('用法: python3 score.py 输入.json [--strict]', file=sys.stderr)
        return 2
    try:
        result = score(json.loads(Path(args[0]).read_text(encoding='utf-8')))
    except (OSError, ValueError, TypeError) as exc:
        print(f'评分失败: {exc}', file=sys.stderr)
        return 1
    print(json.dumps(result, ensure_ascii=False, indent=2))
    if not strict:
        return 0
    issues = []
    if result['duplicate_warnings']:
        issues.append('存在近似重复提醒')
    if not result['jd_coverage']['provided']:
        issues.append('缺少 jd_requirements，无法核对 JD 覆盖率')
    elif result['jd_coverage']['uncovered']:
        issues.append('存在未被评分项覆盖的 JD 要求')
    if issues:
        print('--strict 检查未通过：' + '；'.join(issues) + '。请修正后重新运行。', file=sys.stderr)
        return 3
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))

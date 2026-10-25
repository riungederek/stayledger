"""Deterministic pricing assessment. The model reads evidence; this module does the arithmetic.

Input is the model's structured extraction (damage findings and estimate components, each
citing an uploaded document or a benchmark). Output is the recommended amount per item.
Nothing here trusts a model-supplied total: citations are checked, benchmark prices are
capped at the published range, depreciation uses the reference useful-life table, and the
recommendation never exceeds what the host requested.
"""
import json
import re
from decimal import Decimal
from fractions import Fraction
from pathlib import Path
from .domain import require

REFERENCE_PATH = Path(__file__).resolve().parents[2] / 'docs' / 'evidence-assessment-training-data.json'
TOLERANCE_PERCENT = 10  # a request this close to the recommendation is "reasonable", not "overpriced"
VERDICTS = ('reasonable', 'overpriced', 'insufficient_evidence', 'not_supported')


def load_reference(path=REFERENCE_PATH):
    data = json.loads(Path(path).read_text(encoding='utf-8'))
    tables = data['reference_tables']
    return {'benchmarks': {b['id']: b for b in tables['repair_cost_benchmarks']['items']},
            'useful_life': tables['useful_life_years']['items'],
            'principles': tables['assessment_principles']['items'],
            'platform_rules': tables['platform_rules_airbnb_host_damage_protection'],
            'sources': {s['id']: s for s in data['sources']}}


def money(cents):
    return f'${cents // 100:,}.{cents % 100:02d}'


def benchmark_ceiling(benchmark):
    """Highest unit price a benchmark supports, or None for percentage add-ons."""
    for key in ('high_cents', 'price_cents'):
        if type(benchmark.get(key)) is int:
            return benchmark[key]
    tiers = benchmark.get('tiers_cents')
    return max(high for _, high in tiers.values()) if tiers else None


def quantity(value):
    require(isinstance(value, (int, float)) and not isinstance(value, bool) and 0 < value <= 100000,
            'Component quantity must be a positive number')
    return Fraction(str(value))


def dollar_amounts(text):
    """Every $-prefixed amount in a document, in cents."""
    return {int(Decimal(m.replace(',', '')) * 100) for m in re.findall(r'\$\s?(\d[\d,]*(?:\.\d{1,2})?)', text)}


def assess_item(item, finding, doc_ids, reference, doc_texts=None):
    """Turn one item's model finding into a checked, recomputed recommendation."""
    requested = item['requested_cents']
    flags, lines, cited = list(finding.get('flags', [])), [], set()
    damage = finding['damage']
    for c in damage['citations']:
        if c['doc_id'] in doc_ids:
            cited.add(c['doc_id'])
        else:
            flags.append(f"Damage citation {c['doc_id']} is not an uploaded document; ignored.")
    for comp in finding['estimate_components']:
        doc, bench = comp.get('doc_id'), comp.get('benchmark_id')
        source = doc if comp['basis'] == 'document' else bench
        if comp['basis'] == 'document' and doc not in doc_ids:
            flags.append(f"Removed '{comp['description']}': cites {doc}, which is not an uploaded document.")
            continue
        if comp['basis'] == 'benchmark' and bench not in reference['benchmarks']:
            flags.append(f"Removed '{comp['description']}': unknown benchmark {bench}.")
            continue
        try:
            qty = quantity(comp['quantity'])
        except Exception:
            flags.append(f"Removed '{comp['description']}': invalid quantity.")
            continue
        unit = comp['unit_cents']
        if type(unit) is not int or unit < 0:
            flags.append(f"Removed '{comp['description']}': unit price must be whole cents.")
            continue
        text = (doc_texts or {}).get(doc) if comp['basis'] == 'document' else None
        if text and unit:
            amounts = dollar_amounts(text)
            # Small models sometimes return dollars in a cents field; correct only when the cited document proves it.
            if unit not in amounts and unit * 100 in amounts:
                flags.append(f"'{comp['description']}': unit price read as {money(unit)} but {doc} says {money(unit * 100)}; corrected from the document.")
                unit *= 100
        if comp['basis'] == 'benchmark':
            ceiling = benchmark_ceiling(reference['benchmarks'][bench])
            if ceiling is not None and unit > ceiling:
                flags.append(f"'{comp['description']}' capped at the {bench} benchmark high of {money(ceiling)}.")
                unit = ceiling
        if doc:
            cited.add(doc)
        total = round(qty * unit)
        lines.append({'description': comp['description'], 'quantity': float(qty), 'unit_cents': unit,
                      'total_cents': total, 'basis': comp['basis'], 'source': source, 'detail': comp['detail']})
    base = sum(line['total_cents'] for line in lines)
    recommended, depreciation = base, None
    dep = finding['depreciation']
    if dep['applies'] and lines:
        life = reference['useful_life'].get(dep.get('useful_life_key') or '')
        age = dep.get('item_age_years')
        if life and isinstance(age, (int, float)) and age >= 0 and dep.get('age_doc_id') in doc_ids:
            remaining = max(Fraction(life) - Fraction(str(age)), Fraction(0))
            recommended = round(base * remaining / life)
            cited.add(dep['age_doc_id'])
            depreciation = {'useful_life_years': life, 'item_age_years': age, 'remaining_years': float(remaining),
                            'calculation': f'{money(base)} x {float(remaining):g} / {life} remaining years = {money(recommended)}'}
            if not remaining:
                flags.append('Item is at or past its useful life: only nominal damages are supported; a human sets the amount.')
        else:
            flags.append('Depreciation may apply but item age or useful life is not established from a cited document; amount not reduced.')
    recommended = min(recommended, requested)
    if damage['cause_consistent_with_stay'] == 'no' or damage['severity'] == 'none_visible':
        verdict, recommended = 'not_supported', 0
    elif not lines:
        verdict, recommended = 'insufficient_evidence', None
    elif recommended * 100 < requested * (100 - TOLERANCE_PERCENT):
        verdict = 'overpriced'
    else:
        verdict = 'reasonable'
    return {'item_id': item['id'], 'name': item['name'], 'requested_cents': requested,
            'recommended_cents': recommended, 'reduction_cents': None if recommended is None else requested - recommended,
            'verdict': verdict, 'suggested_label': finding['label'], 'damage': damage,
            'scope_matches_damage': finding['scope_matches_damage'], 'scope_reasoning': finding['scope_reasoning'],
            'claimed_line_items': [l for l in finding['claimed_line_items'] if l['doc_id'] in doc_ids],
            'estimate_lines': lines, 'base_estimate_cents': base, 'depreciation': depreciation,
            'cited_documents': sorted(cited), 'flags': flags,
            'evidence_requests': finding['evidence_requests'], 'explanation': finding['explanation']}


def assess(claim, extraction, doc_ids, reference, doc_texts=None):
    findings = {f['item_id']: f for f in extraction['items']}
    items = []
    for item in claim['items']:
        if item['id'] in findings:
            items.append(assess_item(item, findings[item['id']], set(doc_ids), reference, doc_texts))
        else:
            items.append({'item_id': item['id'], 'name': item['name'], 'requested_cents': item['requested_cents'],
                          'recommended_cents': None, 'reduction_cents': None, 'verdict': 'insufficient_evidence',
                          'flags': ['The review returned no finding for this item.'], 'estimate_lines': [],
                          'cited_documents': [], 'evidence_requests': [], 'explanation': ''})
    known = [i['recommended_cents'] for i in items if i['recommended_cents'] is not None]
    return {'items': items,
            'requested_cents': sum(i['requested_cents'] for i in items),
            'recommended_cents': sum(known) if len(known) == len(items) else None,
            'overpriced': any(i['verdict'] == 'overpriced' for i in items),
            'needs_human_review': True,
            'disclaimer': 'Recommendation for human review. Not a coverage, liability or payout decision.'}

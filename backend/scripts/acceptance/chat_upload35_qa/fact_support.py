"""Independent fact/citation receipt checks; fixed author facts never learned from answers."""
from common import ContractBlocked, HERE, check_hash, read_json, require


def reviewed_support(case, phrase, refs, *, contains, tolerant, citation):
    review=case.get('semantic_review',{})
    if review.get('verdict') != 'pass' or not review.get('reviewer') or not review.get('notes') or not check_hash(review.get('evidence_sha256')):
        raise ContractBlocked('independent fact_support review required: '+phrase)
    if 'fact_support' not in review:
        raise ContractBlocked('independent fact_support review required: '+phrase)
    values=review['fact_support']
    require(isinstance(values,list),'fact_support must be explicit reviewed quotations')
    matches=[v for v in values if v.get('source_phrase') == phrase]
    if not matches:
        raise ContractBlocked('independent fact_support review required: '+phrase)
    atoms=read_json(HERE/'fact_atoms.json')['cases'].get(case['extension'],{}).get(phrase,[[phrase]])
    for value in matches:
        quote=value.get('answer_quote')
        number=value.get('ref_no')
        require(isinstance(quote,str) and quote and quote in case['answer'],'reviewed fact quotation absent from actual answer')
        require(type(number) is int and number>0 and number in {int(n) for n in citation.findall(case['answer'])},'reviewed fact reference not cited in actual answer')
        require(all(any(contains(quote,token,tolerant) for token in alternatives) for alternatives in atoms),'reviewed quotation lacks fixed fact atoms')
        require(any(r['ref_no']==number and contains(r['actual_text'],phrase,tolerant) for r in refs),'reviewed citation source lacks original author phrase')
    return True

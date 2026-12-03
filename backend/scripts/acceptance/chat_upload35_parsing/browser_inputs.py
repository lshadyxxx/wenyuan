"""Export real identities plus independently frozen facts; never infer assertions from output."""
import argparse
from pathlib import Path
from matrix import HERE, read_json
from run import EVIDENCE, save, digest

def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--state',type=Path,required=True)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    args.state.resolve().relative_to(EVIDENCE.resolve())
    args.output.resolve().relative_to(EVIDENCE.resolve())
    state=read_json(args.state);matrix=read_json(HERE/'expected.json')
    assert state['identity']['expected_sha256']==digest((HERE/'expected.json').read_bytes())
    expected={c['id']:c for c in matrix['positives']+matrix['supplements']}
    cases=[]
    for key,result in state['cases'].items():
        if result.get('negative') or result['status']!='passed':continue
        case=expected[result['case_id']];doc=result['document']
        assert doc['sha256']==case['sha256']
        cases.append(dict(id=key,extension=case['extension'],documentId=doc['id'],sourceFileId=doc['source_file_id'],sourceVersion=case['sha256'],generationId=result['draft']['generation_id'],attemptId=result['parsing']['id'],filename=doc['filename'],format=case['format'],requiredText=case['required_text'],forbiddenText=case.get('forbidden_text',[]),numericPunctuationInsensitive=case.get('numeric_punctuation_insensitive',False)))
    save(args.output,cases)
    print(dict(cases=len(cases),source=str(args.state),expected_sha256=state['identity']['expected_sha256']))

if __name__=='__main__':main()
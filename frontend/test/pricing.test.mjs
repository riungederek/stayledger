import assert from 'node:assert/strict';
import {parseDollars,mediaType,renderResult} from '../src/pricing.mjs';
assert.equal(parseDollars('$1,250.5'),125050);assert.equal(parseDollars('450'),45000);assert.equal(parseDollars('4.505'),null);assert.equal(parseDollars('abc'),null);
assert.equal(mediaType({type:'',name:'notes.MD'}),'text/markdown');
const html=renderResult({requested_cents:150000,recommended_cents:25000,overpriced:true,disclaimer:'For human review',run:{model:'m',prompt_version:'v'},
  documents:[{doc_id:'DOC-1',kind:'inspection',summary:'<script>x</script>',document_date:null,authenticity_concerns:[]}],
  items:[{name:'Floor',verdict:'overpriced',requested_cents:150000,recommended_cents:25000,damage:{severity:'minor',cause_consistent_with_stay:'yes',description:'Gouge',extent:'10 in',citations:[{doc_id:'DOC-1'}]},
    estimate_lines:[{description:'Spot repair',detail:'',quantity:1,unit_cents:25000,total_cents:25000,source:'DOC-2'},{description:'Blend',detail:'',quantity:1,unit_cents:0,total_cents:0,source:'hardwood_spot_repair'}],flags:['Scope too broad'],evidence_requests:[]}]},
  new Map([['DOC-1','gouge.jpg'],['DOC-2','quote.pdf']]));
assert.match(html,/Priced too high/);assert.match(html,/\$250\.00/);assert.match(html,/data-cite="DOC-2"/);assert.match(html,/cite bm/);
assert.doesNotMatch(html,/<script>/,'model text must be escaped');
console.log('PASS: pricing page parses dollars, renders verdicts with clickable citations, and escapes model output.');

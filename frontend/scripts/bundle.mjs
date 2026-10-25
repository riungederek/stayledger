import fs from 'node:fs';
const src=new URL('../src/',import.meta.url),out=new URL('../build/',import.meta.url);
const read=f=>fs.readFileSync(new URL(f,src),'utf8');
const pricing=read('pricing.mjs').replaceAll('export ','');
const app=read('app.mjs').replace(/^(import [^\r\n]*\r?\n)+/,'');
// caseflow.mjs is imported as a namespace; inline it as an object with the same names.
const flow=read('caseflow.mjs').replace(/^import [^\r\n]*\r?\n/,'');
const caseflow='const caseflow=(()=>{'+flow.replace(/export (const|async function|function) /g,'$1 ')+'\nreturn {init,reset,current,call,act,section};})();';
const css=read('style.css');
const html=read('index.html').replace('<link rel="stylesheet" href="style.css">',()=>'<style>'+css+'</style>').replace('<script type="module" src="app.mjs"></script>',()=>'<script type="module">'+pricing+'\n'+caseflow+'\n'+app+'</script>');
fs.mkdirSync(out,{recursive:true});
fs.writeFileSync(new URL('HostMortem.html',out),html);
// The landing page is already self-contained; only its links to the dashboard change name.
fs.writeFileSync(new URL('landing.html',out),read('landing.html').replaceAll("href=\"index.html\"",'href="HostMortem.html"').replaceAll("location.href='index.html'","location.href='HostMortem.html'"));
console.log('Standalone app created: frontend/build/HostMortem.html (+ landing.html)');

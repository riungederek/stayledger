import fs from 'node:fs';
const src=new URL('../src/',import.meta.url),out=new URL('../build/',import.meta.url);
const read=f=>fs.readFileSync(new URL(f,src),'utf8');
const pricing=read('pricing.mjs').replaceAll('export ','');
const app=read('app.mjs').replace(/^import [^\r\n]*\r?\n/,'');
const css=read('style.css');
const html=read('index.html').replace('<link rel="stylesheet" href="style.css">',()=>'<style>'+css+'</style>').replace('<script type="module" src="app.mjs"></script>',()=>'<script type="module">'+pricing+'\n'+app+'</script>');
fs.mkdirSync(out,{recursive:true});
fs.writeFileSync(new URL('Stayledger.html',out),html);
// The explainer is already self-contained; only its links back to the app change name.
console.log('Standalone app created: frontend/build/Stayledger.html');

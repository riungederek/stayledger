import fs from 'node:fs';
const engine=fs.readFileSync('dist/engine.mjs','utf8').replaceAll('export ','');
const app=fs.readFileSync('dist/app.mjs','utf8').replace(/^import [^\r\n]*\r?\n/,'');
const css=fs.readFileSync('dist/style.css','utf8');
const html=fs.readFileSync('dist/index.html','utf8').replace('<link rel="stylesheet" href="style.css">',()=>'<style>'+css+'</style>').replace('<script type="module" src="app.mjs"></script>',()=>'<script type="module">'+engine+'\n'+app+'</script>');
fs.writeFileSync('Stayledger.html',html);
console.log('Standalone app created: Stayledger.html');

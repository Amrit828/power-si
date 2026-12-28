import {readFileSync, mkdirSync, writeFileSync} from 'node:fs';
import {dirname} from 'node:path';
import ts from 'typescript';

function build(path, source) {
  const out = '.bridge/' + path + '.js';
  mkdirSync(dirname(out), {recursive:true});
  const compiled = ts.transpileModule(source, {compilerOptions:{
    module:ts.ModuleKind.CommonJS, target:ts.ScriptTarget.ES2022, esModuleInterop:true
  }});
  writeFileSync(out, compiled.outputText);
}
for (const path of ['types','metrics/mrr','metrics/plans','stripe/client']) {
  build(path,readFileSync('upstream/stripe-analytics-mcp/src/' + path + '.ts','utf8'));
}

// Compile only the stateless parsers. Do not initialize the Deno server or Supabase.
const source = readFileSync('upstream/watch2compete/supabase/functions/scrape-competitor/index.ts','utf8');
const file = ts.createSourceFile('parser.ts',source,ts.ScriptTarget.Latest,true);
const names = ['extractStructuredData','scrapeSemanticHTML','extractUpdateFromElement'];
const functions = file.statements.filter(s => ts.isFunctionDeclaration(s) && names.includes(s.name.text));
if (functions.length !== names.length) throw Error('watch2compete parser contract changed');
build('watch', "import {DOMParser} from 'linkedom';\n" +
  functions.map(s => 'export ' + s.getText(file)).join('\n'));

// Retain the B2B dashboard's typography, palette and chart tokens without its sample data.
const base = 'upstream/b2b-saas-revenue-quality-churn-os/';
const template = readFileSync(base+'src/dashboard/_template.html','utf8');
const license = readFileSync(base+'LICENSE','utf8');
const tokens = template.match(/:root,[\s\S]*?(?=\* \{ box-sizing: border-box)/);
if (!tokens) throw Error('Revenue dashboard template changed');
writeFileSync('.bridge/revenue.css','/* Adapted from the Revenue Quality dashboard.\n'+license+'*/\n'+tokens[0]);

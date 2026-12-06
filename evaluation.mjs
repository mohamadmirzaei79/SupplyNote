import {readFileSync} from 'node:fs';
import {answer} from './engine.mjs';

const load = name => JSON.parse(readFileSync(new URL(name, import.meta.url), 'utf8'));
const snapshot = load('erp.json');
const model = load('model.json');
const cases = load('evaluation.json');
const results = cases.map(({question, context, intent, citations, includes}) => {
  const reply = answer(snapshot, model, question, context);
  const intentMatch = reply.trace.intent === intent;
  const citationsMatch = citations.length === reply.sources.length &&
    citations.every(reference => reply.sources.includes(reference));
  const answerMatch = includes.every(fragment => reply.text.includes(fragment));
  return {question, intentMatch, citationsMatch, answerMatch, passed: intentMatch && citationsMatch && answerMatch};
});
const passed = results.filter(result => result.passed).length;
console.log(JSON.stringify({passed, total: results.length, results}, null, 2));
process.exitCode = passed === results.length ? 0 : 1;

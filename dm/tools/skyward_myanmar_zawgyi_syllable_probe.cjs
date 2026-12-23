#!/usr/bin/env node
'use strict';

// Diagnostic only: Knayi's Zawgyi-specific syllable boundaries, not word segmentation.
// Keep every non-Myanmar run (ASCII, punctuation, whitespace, markup) byte-for-byte unchanged.
const fs = require('node:fs');
const path = require('node:path');
const knayi = require('knayi-myscript');

const samples = [
  ['ျဖင့္', 'ျဖင့္'],
  ['ေၾကာင့္', 'ေၾကာင့္'],
  ['ႏွင့္', 'ႏွင့္'],
  ['ျခေသၤ့', 'ျခေသၤ့'],
  ['ေရာမလကၤာ', 'ေရာ|မလကၤာ'],
  ['ကက', 'ကက'],
  ['ကေလး', 'ကေလး'],
  ['ကၾကပါ', 'ကၾက|ပါ'],
  ['က္က', 'က္|က'],
  ['ေဆာင္ရြက္ေနၾကပါသည္', 'ေဆာင္|ရြက္|ေန|ၾက|ပါ|သည္'],
];

function splitMyanmarRun(run) {
  // A separator not used in the Myanmar block; Knayi inserts it only at syllable boundaries.
  return knayi.syllBreak(run, 'zawgyi', '|').split('|');
}

function segmentPreservingText(text) {
  const chunks = [];
  let i = 0;
  while (i < text.length) {
    const isMyanmar = /[\u1000-\u109f]/.test(text[i]);
    let j = i + 1;
    while (j < text.length && /[\u1000-\u109f]/.test(text[j]) === isMyanmar) j++;
    const part = text.slice(i, j);
    if (isMyanmar) chunks.push(...splitMyanmarRun(part));
    else chunks.push(part);
    i = j;
  }
  if (chunks.join('') !== text) throw new Error('Segmentation did not reconstruct input exactly');
  return chunks;
}

for (const [input, expected] of samples) {
  const actual = splitMyanmarRun(input).join('|');
  if (actual !== expected) {
    throw new Error('Knayi regression sample failed: ' + JSON.stringify({input, expected, actual}));
  }
}
const reconstructionSamples = [
  'Hello ကမ္ဘာ! 123',
  'ျဖင့္  ေၾကာင့္\\nႏွင့္',
  '⟦TAG⟧ ကေလး {0} %s — ကၾကပါ',
  'ABC၊ ျမန္မာစာ။ XYZ',
];
for (const sample of reconstructionSamples) segmentPreservingText(sample);

const inputDir = process.argv[2];
if (!inputDir) throw new Error('Usage: probe.cjs <converted-jsonl-directory>');
const files = fs.readdirSync(inputDir).filter(x => x.endsWith('.jsonl')).sort();
if (!files.length) throw new Error('No converted JSONL files found');

let records = 0;
let nonEmpty = 0;
let myanmarRuns = 0;
let syllables = 0;
let nonMyanmarChunks = 0;
let reconstructed = 0;
for (const file of files) {
  const lines = fs.readFileSync(path.join(inputDir, file), 'utf8').split(/\r?\n/);
  for (const line of lines) {
    if (!line.trim()) continue;
    const record = JSON.parse(line);
    if (typeof record.translation_text !== 'string') throw new Error('Missing translation_text');
    records++;
    if (record.translation_text.length) nonEmpty++;
    const chunks = segmentPreservingText(record.translation_text);
    reconstructed++;
    for (const chunk of chunks) {
      if (/^[\u1000-\u109f]+$/.test(chunk)) syllables++;
      else nonMyanmarChunks++;
    }
    const runs = record.translation_text.match(/[\u1000-\u109f]+/g) || [];
    myanmarRuns += runs.length;
  }
}
console.log(JSON.stringify({
  status: 'PASS',
  knayi_version: knayi.version,
  input_files: files.length,
  records,
  non_empty_translations: nonEmpty,
  myanmar_runs: myanmarRuns,
  syllable_chunks: syllables,
  non_myanmar_chunks_preserved: nonMyanmarChunks,
  exact_reconstruction_records: reconstructed,
  regression_samples: samples.length,
  reconstruction_samples: reconstructionSamples.length,
  text_content_printed: false,
  production_mapping_or_font_build: false
}, null, 2));

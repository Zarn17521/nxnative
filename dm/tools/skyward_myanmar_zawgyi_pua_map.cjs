#!/usr/bin/env node
'use strict';

// Build a deterministic one-PUA-per-Knayi-Zawgyi-syllable map.
// Mapping and transformed JSONL contain private subtitle text and stay on the runner.
const fs = require('node:fs');
const path = require('node:path');
const crypto = require('node:crypto');
const knayi = require('knayi-myscript');

const PUA_START = 0xE000;
const PUA_END = 0xF8FF;
const isMyanmarCodePoint = cp =>
  (cp >= 0x1000 && cp <= 0x109F) ||
  (cp >= 0xA9E0 && cp <= 0xA9FF) ||
  (cp >= 0xAA60 && cp <= 0xAA7F);
const isMyanmarChar = ch => isMyanmarCodePoint(ch.codePointAt(0));

function splitMyanmarRun(run) {
  const result = knayi.syllBreak(run, 'zawgyi', '|').split('|');
  if (!result.length || result.some(x => !x)) {
    throw new Error('Knayi returned an empty Zawgyi syllable');
  }
  if (result.join('') !== run) {
    throw new Error('Knayi syllable split did not reconstruct its input');
  }
  return result;
}

function segmentText(value) {
  const chunks = [];
  let i = 0;
  while (i < value.length) {
    const cp = value.codePointAt(i);
    const ch = String.fromCodePoint(cp);
    const isMyanmar = isMyanmarCodePoint(cp);
    let j = i + ch.length;
    while (j < value.length) {
      const next = String.fromCodePoint(value.codePointAt(j));
      if (isMyanmarCodePoint(value.codePointAt(j)) !== isMyanmar) break;
      j += next.length;
    }
    const part = value.slice(i, j);
    if (isMyanmar) chunks.push(...splitMyanmarRun(part));
    else chunks.push(part);
    i = j;
  }
  if (chunks.join('') !== value) {
    throw new Error('Segmented text failed exact reconstruction');
  }
  return chunks;
}

function compareCodepointStrings(a, b) {
  const aa = Array.from(a, ch => ch.codePointAt(0));
  const bb = Array.from(b, ch => ch.codePointAt(0));
  const length = Math.min(aa.length, bb.length);
  for (let i = 0; i < length; i++) {
    if (aa[i] !== bb[i]) return aa[i] - bb[i];
  }
  return aa.length - bb.length;
}

function buildMapping(texts) {
  const unique = new Set();
  for (const text of texts) {
    for (const chunk of segmentText(text)) {
      if (Array.from(chunk).some(isMyanmarChar)) unique.add(chunk);
    }
  }
  const clusters = [...unique].sort(compareCodepointStrings);
  const capacity = PUA_END - PUA_START + 1;
  if (!clusters.length) throw new Error('No Zawgyi syllables found in converted translations');
  if (clusters.length > capacity) {
    throw new Error('PUA capacity exceeded: ' + clusters.length + ' > ' + capacity);
  }
  const entries = clusters.map((cluster, index) => ({
    codepoint: PUA_START + index,
    pua: 'U+' + (PUA_START + index).toString(16).toUpperCase().padStart(4, '0'),
    cluster,
    cluster_codepoints: Array.from(cluster, ch =>
      'U+' + ch.codePointAt(0).toString(16).toUpperCase().padStart(4, '0')),
    cluster_sha256: crypto.createHash('sha256').update(cluster, 'utf8').digest('hex')
  }));
  return {
    schema_version: 2,
    encoding: 'zawgyi',
    segmentation: 'knayi-myscript@2.10.0:sylBreak(zawgyi)',
    strategy: 'one-PUA-codepoint-per-Knayi-Zawgyi-syllable',
    pua_start: PUA_START,
    pua_end: PUA_START + entries.length - 1,
    syllable_count: entries.length,
    entries
  };
}

function transformText(value, map) {
  const output = [];
  for (const chunk of segmentText(value)) {
    if (Array.from(chunk).some(isMyanmarChar)) {
      const pua = map.get(chunk);
      if (!pua) throw new Error('Unmapped Zawgyi syllable encountered');
      output.push(pua);
    } else {
      output.push(chunk);
    }
  }
  return output.join('');
}

function readJsonlDirectory(inputDir) {
  const files = fs.readdirSync(inputDir).filter(name => name.endsWith('.jsonl')).sort();
  if (!files.length) throw new Error('No converted JSONL files found');
  const records = [];
  for (const file of files) {
    const lines = fs.readFileSync(path.join(inputDir, file), 'utf8').split(/\r?\n/);
    for (const line of lines) {
      if (!line.trim()) continue;
      const row = JSON.parse(line);
      if (typeof row.translation_text !== 'string') {
        throw new Error('JSONL record is missing translation_text');
      }
      records.push({ file, row });
    }
  }
  return { files, records };
}

function runSelfTests() {
  const samples = [
    ['ျဖင့္', ['ျဖင့္']],
    ['ေၾကာင့္', ['ေၾကာင့္']],
    ['ႏွင့္', ['ႏွင့္']],
    ['ျခေသၤ့', ['ျခေသၤ့']],
    ['ေရာမလကၤာ', ['ေရာ', 'မလကၤာ']],
    ['ကက', ['ကက']],
    ['ကေလး', ['ကေလး']],
    ['ကၾကပါ', ['ကၾက', 'ပါ']],
    ['က္က', ['က္', 'က']],
    ['ေဆာင္ရြက္ေနၾကပါသည္', ['ေဆာင္', 'ရြက္', 'ေန', 'ၾက', 'ပါ', 'သည္']]
  ];
  for (const [input, expected] of samples) {
    const actual = splitMyanmarRun(input);
    if (JSON.stringify(actual) !== JSON.stringify(expected)) {
      throw new Error('Knayi Zawgyi regression sample failed');
    }
  }
  const plain = [
    'Hello ကမ္ဘာ! 123',
    'ျဖင့္  ေၾကာင့္\\nႏွင့္',
    '⟦CTRL:0:3:0000⟧ ကေလး {0} %s — ကၾကပါ',
    'ABC၊ ျမန္မာစာ။ XYZ'
  ];
  for (const value of plain) {
    if (segmentText(value).join('') !== value) {
      throw new Error('Exact reconstruction regression failed');
    }
  }
  return { syllable_regression_samples: samples.length, reconstruction_samples: plain.length };
}

function main() {
  const args = process.argv.slice(2);
  const options = {};
  for (let i = 0; i < args.length; i += 2) {
    if (!args[i].startsWith('--') || !args[i + 1]) {
      throw new Error('Usage: script.cjs --input-dir DIR --mapping-out FILE --output-dir DIR');
    }
    options[args[i].slice(2)] = args[i + 1];
  }
  if (options['self-test'] === 'true') {
    console.log(JSON.stringify({ status: 'PASS', ...runSelfTests(), private_text_printed: false }));
    return;
  }
  for (const key of ['input-dir', 'mapping-out', 'output-dir']) {
    if (!options[key]) throw new Error('Missing --' + key);
  }
  const selfTest = runSelfTests();
  const { files, records } = readJsonlDirectory(options['input-dir']);
  const texts = records.map(item => item.row.translation_text);
  const mapping = buildMapping(texts);
  const map = new Map(mapping.entries.map(entry => [entry.cluster, String.fromCodePoint(entry.codepoint)]));
  const reverse = new Map(mapping.entries.map(entry => [String.fromCodePoint(entry.codepoint), entry.cluster]));
  const outputDir = options['output-dir'];
  fs.mkdirSync(outputDir, { recursive: true });
  let transformedSyllables = 0;
  let exactRoundTrips = 0;
  let nonMyanmarPreserved = 0;
  const recordsByFile = new Map(files.map(file => [file, []]));
  for (const { file, row } of records) {
    const original = row.translation_text;
    const converted = transformText(original, map);
    const restored = Array.from(converted, ch => reverse.get(ch) || ch).join('');
    if (restored !== original) throw new Error('PUA reverse-map round-trip failed');
    if (Array.from(converted).some(isMyanmarChar)) {
      throw new Error('Myanmar codepoint remains after PUA transformation');
    }
    transformedSyllables += segmentText(original).filter(chunk =>
      Array.from(chunk).some(isMyanmarChar)).length;
    exactRoundTrips++;
    nonMyanmarPreserved++;
    row.translation_text = converted;
    recordsByFile.get(file).push(JSON.stringify(row));
  }
  for (const [file, lines] of recordsByFile) {
    fs.writeFileSync(path.join(outputDir, file), lines.join('\n') + '\n', 'utf8');
  }
  fs.mkdirSync(path.dirname(options['mapping-out']), { recursive: true });
  fs.writeFileSync(options['mapping-out'], JSON.stringify(mapping, null, 2) + '\n', 'utf8');
  console.log(JSON.stringify({
    status: 'PASS',
    knayi_version: '2.10.0',
    input_files: files.length,
    records: records.length,
    unique_zawgyi_syllables: mapping.syllable_count,
    pua_start: 'U+E000',
    pua_end: 'U+' + mapping.pua_end.toString(16).toUpperCase().padStart(4, '0'),
    transformed_syllable_occurrences: transformedSyllables,
    exact_round_trip_records: exactRoundTrips,
    non_myanmar_text_preserved_records: nonMyanmarPreserved,
    remaining_myanmar_codepoints: 0,
    ...selfTest,
    mapping_and_transformed_text_private: true,
    private_text_printed: false,
    atlas_built: false,
    rfnt_built: false,
    ipa_built: false
  }, null, 2));
}

try {
  main();
} catch (error) {
  console.error(error.message);
  process.exitCode = 1;
}

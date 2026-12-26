import { readFileSync } from 'node:fs';
import { describe, expect, it } from 'vitest';
import type { CodeExploreResponse } from '../src/contracts';
import {
  CODE_EXPLORE_BUDGET_BYTES,
  CODE_EXPLORE_OMITTED_FIELDS,
  formatExplore,
} from '../src/tools/code';

// Field parity (S2, S10): every field of the OpenAPI schema of the explore
// response must be rendered, listed in the documented
// `intentionally omitted` allowlist with a reason, or reported by a truncation
// note. A new backend field in none of the three fails this test.
//
// Also pinned: the field-parity allowlist, the per-field omission reasons and
// the OpenAPI-driven field list.

interface SchemaNode {
  $ref?: string;
  type?: string;
  properties?: Record<string, SchemaNode>;
  items?: SchemaNode;
  anyOf?: SchemaNode[];
  enum?: unknown[];
  required?: string[];
}

interface OpenApiDocument {
  components: { schemas: Record<string, SchemaNode> };
}

type CheckKind = 'value' | 'boolean-label' | 'top-token' | 'nested-container';

interface Check {
  readonly key: string;
  readonly model: string;
  readonly field: string;
  readonly kind: CheckKind;
  readonly expected: string;
}

const doc = JSON.parse(
  readFileSync(new URL('../../../contracts/openapi.json', import.meta.url), 'utf8'),
) as OpenApiDocument;

const docs = readFileSync(new URL('../../../docs/pi-adapter.md', import.meta.url), 'utf8');

function resolveRef(schema: SchemaNode): SchemaNode {
  if (schema.$ref === undefined) return schema;
  const name = schema.$ref.split('/').pop() ?? '';
  const target = doc.components.schemas[name];
  if (target === undefined) throw new Error(`unresolved schema ref ${schema.$ref}`);
  return resolveRef(target);
}

function resolved(schema: SchemaNode): SchemaNode {
  const direct = resolveRef(schema);
  if (direct.anyOf === undefined) return direct;
  const branch = direct.anyOf.find((item) => resolveRef(item).type !== 'null');
  return branch === undefined ? direct : resolved(branch);
}

function refName(schema: SchemaNode | undefined): string | null {
  if (schema === undefined) return null;
  if (schema.$ref !== undefined) return schema.$ref.split('/').pop() ?? null;
  if (schema.anyOf !== undefined) {
    for (const branch of schema.anyOf) {
      const name = refName(branch);
      if (name !== null) return name;
    }
  }
  if (schema.type === 'array') return refName(schema.items);
  return null;
}

let sentinelCounter = 0;
const sentinels = new Map<string, string>();

function sentinel(model: string, field: string): string {
  const key = `${model}.${field}`;
  const existing = sentinels.get(key);
  if (existing !== undefined) return existing;
  sentinelCounter += 1;
  const value = `v${sentinelCounter}v`;
  sentinels.set(key, value);
  return value;
}

function numberSentinel(model: string, field: string): number {
  const key = `${model}.${field}`;
  const existing = sentinels.get(key);
  if (existing !== undefined) return Number(existing);
  sentinelCounter += 1;
  const value = 910000 + sentinelCounter;
  sentinels.set(key, String(value));
  return value;
}

const checks = new Map<string, Check>();

function addCheck(check: Check): void {
  checks.set(check.key, check);
}

function build(schema: SchemaNode, fallbackModel: string, top: boolean): unknown {
  const node = resolved(schema);
  const name = refName(schema) ?? fallbackModel;
  if (node.properties === undefined) return null;
  const out: Record<string, unknown> = {};
  for (const [key, child] of Object.entries(node.properties)) {
    const childResolved = resolved(child);
    const childType = childResolved.type;
    const childModel = childResolved.properties !== undefined ? (refName(child) ?? name) : name;
    const checkKey = `${name}.${key}`;
    if (childResolved.properties !== undefined) {
      addCheck({
        key: checkKey,
        model: name,
        field: key,
        kind: top ? 'top-token' : 'nested-container',
        expected: key,
      });
      out[key] = build(child, childModel, false);
      continue;
    }
    if (childType === 'array') {
      const itemSchema = childResolved.items ?? {};
      const itemResolved = resolved(itemSchema);
      if (itemResolved.properties !== undefined) {
        const itemModel = refName(itemSchema) ?? childModel;
        addCheck({
          key: checkKey,
          model: name,
          field: key,
          kind: top ? 'top-token' : 'nested-container',
          expected: key,
        });
        out[key] = [build(itemSchema, itemModel, false)];
        continue;
      }
      const itemType = itemResolved.type;
      if (itemType === 'integer' || itemType === 'number') {
        const value = numberSentinel(name, key);
        addCheck({
          key: checkKey,
          model: name,
          field: key,
          kind: 'value',
          expected: String(value),
        });
        out[key] = [value];
      } else {
        const value = sentinel(name, key);
        addCheck({ key: checkKey, model: name, field: key, kind: 'value', expected: value });
        out[key] = [value];
      }
      continue;
    }
    if (childType === 'boolean') {
      addCheck({
        key: checkKey,
        model: name,
        field: key,
        kind: 'boolean-label',
        expected: `${key}=`,
      });
      out[key] = true;
      continue;
    }
    if (childType === 'integer' || childType === 'number') {
      const value = numberSentinel(name, key);
      addCheck({
        key: checkKey,
        model: name,
        field: key,
        kind: 'value',
        expected: String(value),
      });
      out[key] = value;
      continue;
    }
    const value = sentinel(name, key);
    addCheck({ key: checkKey, model: name, field: key, kind: 'value', expected: value });
    out[key] = value;
  }
  return out;
}

function containsToken(text: string, token: string): boolean {
  const pattern = new RegExp(`(^|[^A-Za-z0-9_])${token}([^A-Za-z0-9_]|$)`);
  return pattern.test(text);
}

const TRUNCATION_FIELDS = new Set([
  'query_truncated',
  'unresolved_budget_shrunk',
  'unresolved_truncated',
  'dropped_blocks',
]);

function isTruncationCovered(check: Check): boolean {
  if (check.model !== 'CodeExploreContextLimitsModel') return false;
  return check.field.startsWith('truncated') || TRUNCATION_FIELDS.has(check.field);
}

function contextLimitsLine(text: string): string {
  return text.split('\n').find((line) => line.startsWith('context_limits:')) ?? '';
}

// Every field outside the omission allowlist and the truncation notes must be
// rendered; the allowlist covers the rest with a documented reason.
function uncoveredFields(text: string, omitted: Readonly<Record<string, string>>): string[] {
  const uncovered: string[] = [];
  const note = contextLimitsLine(text);
  for (const check of checks.values()) {
    if (Object.hasOwn(omitted, check.key)) continue;
    if (isTruncationCovered(check)) {
      if (!note.includes(check.field)) uncovered.push(`${check.key} (truncation note)`);
      continue;
    }
    if (check.kind === 'value') {
      if (!text.includes(check.expected)) uncovered.push(`${check.key} (value)`);
    } else if (check.kind === 'boolean-label') {
      if (!text.includes(check.expected)) uncovered.push(`${check.key} (boolean label)`);
    } else if (check.kind === 'top-token') {
      if (!containsToken(text, check.field)) uncovered.push(`${check.key} (top-level block)`);
    } else if (!text.includes(`${check.field}=`) && !text.includes(`${check.field}:`)) {
      uncovered.push(`${check.key} (nested container)`);
    }
  }
  return uncovered;
}

const responseSchema = doc.components.schemas.CodeExploreResponseModel;
if (responseSchema === undefined) throw new Error('missing CodeExploreResponseModel in openapi');
const fixture = build(responseSchema, 'CodeExploreResponseModel', true) as CodeExploreResponse;

describe('explore response field parity with the OpenAPI schema (S2, S10)', () => {
  it('derives checks for every schema field and flags a field in none of the three groups', () => {
    expect(checks.size).toBeGreaterThan(150);
    const topTokens = [...checks.values()]
      .filter((check) => check.kind === 'top-token')
      .map((check) => check.key)
      .sort();
    expect(topTokens).toEqual(
      [
        'CodeExploreResponseModel.anchor_call_paths',
        'CodeExploreResponseModel.anchors',
        'CodeExploreResponseModel.call_paths',
        'CodeExploreResponseModel.context_limits',
        'CodeExploreResponseModel.dependencies',
        'CodeExploreResponseModel.evidence',
        'CodeExploreResponseModel.freshness',
        'CodeExploreResponseModel.impact',
        'CodeExploreResponseModel.relations',
        'CodeExploreResponseModel.relevant_symbols',
        'CodeExploreResponseModel.snippets',
        'CodeExploreResponseModel.unresolved_callers',
        'CodeExploreResponseModel.unresolved_refs',
      ].sort(),
    );

    const full = formatExplore(fixture, 4_000_000);
    const omitted = { ...CODE_EXPLORE_OMITTED_FIELDS };
    expect(uncoveredFields(full, omitted)).toEqual([]);

    // Dropping one allowlist entry leaves that field in none of the three
    // groups, so a new backend field fails the same way.
    const reduced = { ...omitted };
    delete reduced['CodeRelevantSymbolModel.id'];
    expect(uncoveredFields(full, reduced)).toContain('CodeRelevantSymbolModel.id (value)');

    // A field the renderer does not know about is reported as uncovered.
    expect(uncoveredFields('code explore "q": s', omitted)).toContain(
      'CodeRelevantSymbolModel.file_path (value)',
    );
  });

  it('keeps the omission allowlist aligned with the schema, the code reasons and the docs', () => {
    const schemaKeys = new Set([...checks.values()].map((check) => check.key));
    for (const [key, reason] of Object.entries(CODE_EXPLORE_OMITTED_FIELDS)) {
      expect(schemaKeys.has(key), `${key} is not an explore schema field`).toBe(true);
      expect(reason.trim().length, `${key} has no reason`).toBeGreaterThan(0);
      expect(docs.includes(key), `${key} is not documented in docs/pi-adapter.md`).toBe(true);
    }
  });

  it('renders every field that is neither intentionally omitted nor truncation-reported', () => {
    expect(uncoveredFields(formatExplore(fixture, 4_000_000), CODE_EXPLORE_OMITTED_FIELDS)).toEqual(
      [],
    );
  });

  it('reports the backend truncation fields in the context_limits note', () => {
    const text = formatExplore(fixture, 4_000_000);
    const note = contextLimitsLine(text);
    const truncationFields = [...checks.values()].filter(isTruncationCovered);
    expect(truncationFields.length).toBeGreaterThan(15);
    for (const check of truncationFields) {
      expect(note, check.key).toContain(check.field);
    }
  });

  it('reports adapter truncation for every block dropped by the byte budget', () => {
    const text = formatExplore(fixture, CODE_EXPLORE_BUDGET_BYTES);
    expect(Buffer.byteLength(text, 'utf8')).toBeLessThanOrEqual(CODE_EXPLORE_BUDGET_BYTES);
    const topLevelBlocks = [
      'anchors',
      'anchor_call_paths',
      'unresolved_callers',
      'relevant_symbols',
      'snippets',
      'relations',
      'call_paths',
      'impact',
      'unresolved_refs',
      'dependencies',
      'evidence',
      'freshness',
    ];
    const note = text.split('\n').find((line) => line.startsWith('adapter_truncated:'));
    expect(note).toBeDefined();
    for (const block of topLevelBlocks) {
      const rendered = text.includes(`${block} (`) || text.includes(`${block}:`);
      if (!rendered) expect(note).toContain(block);
    }
  });
});

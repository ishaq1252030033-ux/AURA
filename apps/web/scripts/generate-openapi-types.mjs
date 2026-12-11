import fs from 'node:fs';
import path from 'node:path';
import { fileURLToPath } from 'node:url';

const __filename = fileURLToPath(import.meta.url);
const __dirname = path.dirname(__filename);
const webRoot = path.resolve(__dirname, '..');
const openapiPath = path.resolve(webRoot, '..', '..', 'docs', 'openapi.json');
const outPath = path.resolve(webRoot, 'src', 'api', 'schema.generated.ts');

function schemaNameFromRef(ref) {
  const prefix = '#/components/schemas/';
  if (typeof ref === 'string' && ref.startsWith(prefix)) {
    return ref.slice(prefix.length);
  }
  return 'unknown';
}

function safeIdent(name) {
  return /^[A-Za-z_$][A-Za-z0-9_$]*$/.test(name) ? name : JSON.stringify(name);
}

function toTsType(node, indent = '  ') {
  if (!node || typeof node !== 'object') return 'unknown';
  if (node.$ref) {
    return `components['schemas'][${JSON.stringify(schemaNameFromRef(node.$ref))}]`;
  }
  if (Array.isArray(node.anyOf)) {
    const members = Array.from(new Set(node.anyOf.map((item) => toTsType(item, indent))));
    return members.length > 0 ? members.join(' | ') : 'unknown';
  }
  if (Array.isArray(node.oneOf)) {
    const members = Array.from(new Set(node.oneOf.map((item) => toTsType(item, indent))));
    return members.length > 0 ? members.join(' | ') : 'unknown';
  }
  if (Array.isArray(node.allOf)) {
    const members = node.allOf.map((item) => toTsType(item, indent));
    return members.length > 0 ? members.join(' & ') : 'unknown';
  }
  if ('const' in node) {
    return JSON.stringify(node.const);
  }
  if (Array.isArray(node.enum)) {
    return node.enum.map((v) => JSON.stringify(v)).join(' | ');
  }

  const rawType = node.type;
  if (Array.isArray(rawType)) {
    const members = rawType.map((t) => toTsType({ ...node, type: t }, indent));
    return Array.from(new Set(members)).join(' | ');
  }

  switch (rawType) {
    case 'null':
      return 'null';
    case 'boolean':
      return 'boolean';
    case 'integer':
    case 'number':
      return 'number';
    case 'string':
      return 'string';
    case 'array': {
      const itemType = node.items ? toTsType(node.items, indent) : 'unknown';
      const needsParens = itemType.includes('|') || itemType.includes('&');
      return needsParens ? `(${itemType})[]` : `${itemType}[]`;
    }
    case 'object':
    default: {
      const props = node.properties && typeof node.properties === 'object' ? node.properties : null;
      const required = new Set(Array.isArray(node.required) ? node.required : []);
      if (props && Object.keys(props).length > 0) {
        const lines = Object.keys(props)
          .sort()
          .map((key) => {
            const opt = required.has(key) ? '' : '?';
            const propType = toTsType(props[key], `${indent}  `);
            return `${indent}${safeIdent(key)}${opt}: ${propType};`;
          });
        if (node.additionalProperties && typeof node.additionalProperties === 'object') {
          lines.push(`${indent}[key: string]: ${toTsType(node.additionalProperties, `${indent}  `)};`);
        }
        return `{\n${lines.join('\n')}\n${indent.slice(2)}}`;
      }
      if (node.additionalProperties && typeof node.additionalProperties === 'object') {
        return `Record<string, ${toTsType(node.additionalProperties, indent)}>`;
      }
      if (rawType === 'object' || node.additionalProperties === true || props) {
        return 'Record<string, unknown>';
      }
      return 'unknown';
    }
  }
}

export function renderGeneratedTypes(openapi) {
  const schemas = openapi?.components?.schemas ?? {};
  const schemaNames = Object.keys(schemas).sort();
  const lines = [
    '/** AUTO-GENERATED from docs/openapi.json via scripts/generate-openapi-types.mjs. Do not edit manually. */',
    '',
    'export interface ApiErrorDetail {',
    '  code: string;',
    '  message: string;',
    '  details?: unknown;',
    '  request_id?: string;',
    '  timestamp?: string;',
    '}',
    '',
    'export interface ApiErrorEnvelope {',
    '  error: ApiErrorDetail;',
    '}',
    '',
    'export interface components {',
    '  schemas: {',
  ];

  for (const name of schemaNames) {
    const tsBody = toTsType(schemas[name], '      ');
    lines.push(`    ${JSON.stringify(name)}: ${tsBody};`);
  }

  lines.push('  };');
  lines.push('}');
  lines.push('');

  const pathsObj = openapi?.paths ?? {};
  const pathKeys = Object.keys(pathsObj).sort();
  lines.push('export type ApiPath =');
  for (const p of pathKeys) {
    lines.push(`  | ${JSON.stringify(p)}`);
  }
  lines.push(';');
  lines.push('');
  return lines.join('\n');
}

const isCheck = process.argv.includes('--check');
if (!fs.existsSync(openapiPath)) {
  console.error(`CONTRACT_DRIFT: Missing OpenAPI schema at ${openapiPath}`);
  process.exit(1);
}
const openapi = JSON.parse(fs.readFileSync(openapiPath, 'utf8'));
const generated = renderGeneratedTypes(openapi);

if (isCheck) {
  if (!fs.existsSync(outPath)) {
    console.error(`CONTRACT_DRIFT: Missing ${outPath}. Run "pnpm run generate:types".`);
    process.exit(1);
  }
  const existing = fs.readFileSync(outPath, 'utf8').replace(/\r\n/g, '\n');
  if (existing !== generated.replace(/\r\n/g, '\n')) {
    console.error('CONTRACT_DRIFT_DETECTED: src/api/schema.generated.ts is out of date with docs/openapi.json.');
    process.exit(1);
  }
  console.log('TS_OPENAPI_CONTRACT_OK');
} else {
  fs.writeFileSync(outPath, generated, 'utf8');
  console.log(`TS_OPENAPI_GENERATED (${outPath})`);
}

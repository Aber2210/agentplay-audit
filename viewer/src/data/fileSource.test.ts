// @vitest-environment node
import fs from 'node:fs';
import path from 'node:path';
import { gzipSync } from 'node:zlib';
import { describe, expect, it } from 'vitest';
import { isMapFound, sessionMapSchema } from '@/core/schema';
import { fileSource } from './fileSource';
import { MAX_IMPORT_FILE_BYTES } from './parse';

const DEMO = path.resolve(__dirname, '../../public/demo');
const demoFiles = fs
  .readdirSync(DEMO)
  .filter((f) => f !== 'index.json')
  .sort();
const raw = (f: string) => fs.readFileSync(path.join(DEMO, f));
const docs = demoFiles.map((f) => sessionMapSchema.parse(JSON.parse(raw(f).toString('utf8'))));

describe('fileSource', () => {
  it('starts empty and answers like a source with no maps', async () => {
    const src = fileSource();
    expect(src.id).toBe('files:0');
    expect(src.size).toBe(0);
    expect(await src.status()).toEqual({
      success: true,
      available: false,
      mapCount: 0,
      latestSessionDate: null,
    });
    expect(await src.sessions({})).toMatchObject({ sessions: [], hasMore: false });
    expect(await src.maps(['missing'])).toMatchObject({
      maps: [{ sessionId: 'missing', status: 'not_found' }],
    });
    await expect(
      src.fetchMap({
        sessionId: 'missing',
        url: 'memory:missing',
        schemaVersion: 1,
        contentHash: 'x',
        bytesGz: null,
      })
    ).rejects.toMatchObject({ code: 'not_found', message: 'map not open' });
  });

  it('opens valid maps, reports failures and serves the stored documents', async () => {
    const src = fileSource();
    const [firstDoc, secondDoc] = docs;
    const first = new File([raw(demoFiles[0])], 'first.json');
    const second = new File([raw(demoFiles[1])], 'second.json');
    const reGz = new File([gzipSync(raw(demoFiles[0]))], 'first.json.gz');
    const bad = new File(['{'], 'bad.json');
    const wrongSchema = new File(
      [JSON.stringify({ ...firstDoc, schema: 'agentplay/v2' })],
      'old.json'
    );
    const huge = {
      name: 'huge.json',
      size: MAX_IMPORT_FILE_BYTES + 1,
      arrayBuffer: () => {
        throw new Error('oversized file must not be read');
      },
    } as unknown as File;

    const res = await src.addFiles([first, second, bad, wrongSchema, huge, reGz]);
    expect(res.added).toEqual([
      firstDoc.session.id,
      secondDoc.session.id,
      firstDoc.session.id,
    ]);
    expect(res.failed).toEqual([
      { name: 'bad.json', reason: 'not valid JSON' },
      { name: 'old.json', reason: 'not an agentplay v1 document' },
      { name: 'huge.json', reason: 'map is too large to open' },
    ]);
    expect(src.size).toBe(2);
    expect(src.id).toBe('files:1');

    const status = await src.status();
    expect(status.mapCount).toBe(2);
    expect(status.available).toBe(true);
    const dates = [firstDoc.session.startedAt, secondDoc.session.startedAt]
      .map((d) => d.slice(0, 10))
      .sort();
    expect(status.latestSessionDate).toBe(dates[1]);

    const listed = await src.sessions({ pageSize: 1 });
    expect(listed.sessions).toHaveLength(1);
    expect(listed.hasMore).toBe(true);
    const next = await src.sessions({ pageSize: 1, cursor: listed.nextCursor });
    expect(next.sessions).toHaveLength(1);
    expect(next.hasMore).toBe(false);

    const batch = await src.maps([firstDoc.session.id, secondDoc.session.id, 'missing']);
    expect(batch.success).toBe(true);
    expect(batch.maps[2]).toEqual({ sessionId: 'missing', status: 'not_found' });
    const meta = batch.maps[0];
    if (!isMapFound(meta)) throw new Error('expected a found map');
    expect(meta.url).toBe(`memory:${encodeURIComponent(firstDoc.session.id)}`);
    expect(meta.schemaVersion).toBe(1);
    expect(meta.contentHash).toBeTruthy();
    expect(meta.bytesGz).toBe(gzipSync(raw(demoFiles[0])).length);
    const loaded = await src.fetchMap(meta);
    expect(loaded.session.id).toBe(firstDoc.session.id);
  });

  it('replaces a re-opened session and bumps the generation for new files only', async () => {
    const src = fileSource();
    const first = new File([raw(demoFiles[0])], 'first.json');
    await src.addFiles([first]);
    expect(src.id).toBe('files:1');
    // Re-opening the same session replaces it without changing the count.
    const again = await src.addFiles([first]);
    expect(again.added).toEqual([docs[0].session.id]);
    expect(src.size).toBe(1);
    expect(src.id).toBe('files:2');

    const nothing = await src.addFiles([new File(['{'], 'bad.json')]);
    expect(nothing.added).toEqual([]);
    expect(src.size).toBe(1);
    expect(src.id).toBe('files:2');
  });
});

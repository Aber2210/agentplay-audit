import { describe, expect, it } from 'vitest';
import {
  APP_QUERY_PARSERS,
  LIST_FILTER_PARAMS,
  LIST_FILTER_PARSERS,
  SAMPLE_QUERY,
  SAMPLE_SESSION_ID,
  showsOpenedFiles,
} from './sampleMode';

/**
 * "See sample" swaps the whole viewer onto the bundled session the review
 * comments are about. Two things went wrong with that, and both of them are
 * about state the swap did not own: the filters that decide whether the
 * sample is reachable at all, and the file the reader had opened.
 */
describe('the query "See sample" pushes', () => {
  it('asks for the sample session, in the bundled sessions', () => {
    expect(SAMPLE_QUERY.session).toBe(SAMPLE_SESSION_ID);
    expect(SAMPLE_QUERY.demo).toBe('1');
    // ...with the locked block revealed, which is the point of going there.
    expect(SAMPLE_QUERY.sample).toBe('1');
  });

  it('clears every filter the sessions list applies', () => {
    // The explorer selects the first row of the FILTERED list when the
    // session it is asked for is not in it. A search or a time window that
    // excludes the sample therefore landed the reader on a different
    // session, with the preview still blurred. A new list
    // filter has to be cleared here too, which is what this asserts.
    for (const key of LIST_FILTER_PARAMS)
      expect(SAMPLE_QUERY[key], `${key} is cleared`).toBeNull();
    expect([...LIST_FILTER_PARAMS]).toEqual(['sq', 'win']);
    // Bound to the actual App query schema and parser registry, not a free-standing array.
    expect(Object.keys(LIST_FILTER_PARSERS)).toEqual([...LIST_FILTER_PARAMS]);
    for (const key of LIST_FILTER_PARAMS) {
      expect(key in APP_QUERY_PARSERS).toBe(true);
      expect(key in SAMPLE_QUERY).toBe(true);
    }
  });

  it('does not clear them by leaving them out of the query', () => {
    // nuqs leaves an omitted key alone, so an absent key is not a cleared
    // one: each has to be present and null.
    for (const key of LIST_FILTER_PARAMS)
      expect(Object.hasOwn(SAMPLE_QUERY, key), `${key} is written`).toBe(true);
  });
});

describe('the sample over an opened file', () => {
  const opened = { showFiles: true, fileCount: 1 };

  it('bypasses the opened file rather than closing it', () => {
    expect(showsOpenedFiles({ ...opened, sampleActive: true })).toBe(false);
    // Leaving the sample is only the URL changing -- the browser's Back
    // button restores nothing else -- so the opened file has to come back
    // from state the swap never touched.
    expect(showsOpenedFiles({ ...opened, sampleActive: false })).toBe(true);
  });

  it('shows the base source when no file is open', () => {
    expect(
      showsOpenedFiles({ showFiles: false, fileCount: 1, sampleActive: false })
    ).toBe(false);
    // Nothing opened yet: `showFiles` can be true before a file lands.
    expect(
      showsOpenedFiles({ showFiles: true, fileCount: 0, sampleActive: false })
    ).toBe(false);
  });
});

import assert from 'node:assert/strict'
import { breakpointWide, CHAT_WIDE_QUERY } from './useChatLayout.ts'

// The pure rule must agree exactly with the CSS media query used by styles.
assert.equal(CHAT_WIDE_QUERY, '(min-width: 1180px)', 'query text drives both JS and CSS')
for (const width of [320, 640, 900, 1179, 1179.999]) assert.equal(breakpointWide(width), false, 'narrow ' + width)
for (const width of [1180, 1181, 1200, 1440, 1920]) assert.equal(breakpointWide(width), true, 'wide ' + width)

console.log('chat layout: breakpoint rule matches CSS wide query; 1179/1180/1181 edges explicit')
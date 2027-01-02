import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { test } from 'node:test'
import { defaultNavigation, navigationTree } from '../src/utils/navigationTree.ts'

const css = readFileSync(new URL('../src/assets/theme.css', import.meta.url), 'utf8')
function color(name) {
  const match = css.match(new RegExp('--kyen-' + name + ':\\s*(#[0-9a-f]{6})', 'i'))
  assert.ok(match, 'Missing token ' + name)
  return match[1]
}
function luminance(hex) {
  const rgb = hex.slice(1).match(/../g).map(n => parseInt(n,16)/255)
    .map(n => n <= .04045 ? n/12.92 : ((n+.055)/1.055)**2.4)
  return rgb[0]*.2126+rgb[1]*.7152+rgb[2]*.0722
}
function contrast(a,b) {
  const x=luminance(a), y=luminance(b)
  return (Math.max(x,y)+.05)/(Math.min(x,y)+.05)
}
test('workspace text and brand retain readable contrast on white', () => {
  for (const name of ['ink','text','muted','brand']) {
    assert.ok(contrast(color(name),color('surface')) >= 4.5, name)
  }
  assert.ok(contrast(color('brand'),color('selected')) >= 4, 'selected navigation')
})
test('all default workspace destinations remain available', () => {
  const items=defaultNavigation()
  assert.equal(items.filter(i=>i.path).length,14)
  assert.equal(navigationTree(items).find(i=>i.id==='catalog').children.length,3)
})

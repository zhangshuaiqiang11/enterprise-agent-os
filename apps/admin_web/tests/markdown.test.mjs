import assert from 'node:assert/strict';
import { test } from 'node:test';
import { JSDOM } from 'jsdom';

const dom = new JSDOM('');
globalThis.window = dom.window;
const { renderMarkdownSafe } = await import('../src/utils/markdown.ts');

function render(source) {
  const element = dom.window.document.createElement('div');
  element.innerHTML = renderMarkdownSafe(source);
  return element;
}

test('renders Chinese chat identities as bold', () => {
  const output = render('你是 **shanghai**，角色是 **advisor（顾问）** 和 **iam_admin（权限管理员）**。');
  assert.deepEqual([...output.querySelectorAll('strong')].map(el => el.textContent), [
    'shanghai', 'advisor（顾问）', 'iam_admin（权限管理员）',
  ]);
});

test('renders emphasis next to Chinese punctuation without spaces', () => {
  const output = render('角色**顾问（advisor）**和**管理员**负责审批。');
  assert.deepEqual([...output.querySelectorAll('strong')].map(el => el.textContent), [
    '顾问（advisor）', '管理员',
  ]);
});

test('renders lists, tables and fenced code', () => {
  const output = render('- 第一项\n- 第二项\n\n| 名称 | 状态 |\n| --- | --- |\n| 审批 | 完成 |\n\n```python\nprint("你好")\n```');
  assert.equal(output.querySelectorAll('li').length, 2);
  assert.equal(output.querySelector('td')?.textContent, '审批');
  assert.match(output.querySelector('pre code')?.textContent ?? '', /你好/);
});

test('does not execute HTML, unsafe links or load remote images', () => {
  const output = render('<img src=x onerror=alert(1)>\n\n[危险](javascript:alert(1))\n\n![图片](https://example.com/tracker.png)');
  assert.equal(output.querySelector('img, script, [onerror], a[href^="javascript:"]'), null);
  assert.match(output.textContent ?? '', /<img/);
});

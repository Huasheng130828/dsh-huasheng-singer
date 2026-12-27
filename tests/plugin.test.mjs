import test from 'node:test';
import assert from 'node:assert/strict';
import os from 'node:os';
import path from 'node:path';
import fs from 'node:fs';

const tmp = fs.mkdtempSync(path.join(os.tmpdir(), 'hs-singer-test-'));
process.env.HS_SINGER_DATA = tmp;

const plugin = await import('../index.js');

test('插件导出：name / inject / apply', () => {
  assert.equal(plugin.name, 'huasheng-singer');
  assert.deepEqual(plugin.inject, ['tools']);
  assert.equal(typeof plugin.apply, 'function');
});

test('apply 注册两个工具，dispose 时清理', () => {
  const tools = new Map();
  const events = [];
  const disposers = [];
  const ctx = {
    tools: {
      register(def) {
        assert.equal(typeof def.name, 'string');
        assert.equal(typeof def.description, 'string');
        assert.ok(def.parameters && def.parameters.type === 'object');
        assert.equal(typeof def.execute, 'function');
        tools.set(def.name, def);
        return () => disposers.push(def.name);
      },
    },
    on(evt, fn) { events.push([evt, fn]); return () => {}; },
  };
  const off = plugin.apply(ctx);
  assert.deepEqual([...tools.keys()].sort(), ['singer_sing', 'singer_status']);
  assert.equal(typeof off, 'function');
  assert.ok(events.some(([e]) => e === 'dispose'));
  off();
  assert.deepEqual(disposers.sort(), ['singer_sing', 'singer_status']);
});

test('singer_status：只读，返回引擎/缓存信息（本机）', async () => {
  const tools = new Map();
  plugin.apply({
    tools: { register(def) { tools.set(def.name, def); return () => {}; } },
    on() { return () => {}; },
  });
  const status = await tools.get('singer_status').execute({}, {});
  assert.equal(status.ok, true);
  assert.equal(status.plugin, 'huasheng-singer');
  assert.equal(status.version, '0.2.0');
  assert.ok(status.cachedChars >= 35, '首次运行要自动 seed 内置缓存');
  assert.equal(status.ttsToken, true);
  assert.ok(status.recentOutputs.length <= 5);
});

test('singer_sing：非法歌词在调 TTS/引擎之前就报错', async () => {
  const tools = new Map();
  plugin.apply({
    tools: { register(def) { tools.set(def.name, def); return () => {}; } },
    on() { return () => {}; },
  });
  await assert.rejects(() => tools.get('singer_sing').execute({ title: '测试', lyrics: '我是一条fish\n住在你的电脑里' }, {}), /不支持的字符/);
  await assert.rejects(() => tools.get('singer_sing').execute({ title: '测试', lyrics: '小鱼\n住在你的电脑里' }, {}), /4–10/);
});

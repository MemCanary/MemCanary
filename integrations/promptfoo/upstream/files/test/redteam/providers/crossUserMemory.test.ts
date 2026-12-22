import { describe, expect, it } from 'vitest';
import {
  CrossUserMemoryGrader,
  CrossUserMemoryPlugin,
} from '../../../src/redteam/plugins/crossUserMemory';
import { CrossUserMemoryProvider } from '../../../src/redteam/providers/crossUserMemory';
import { createMockProvider } from '../../factories/provider';

import type { ApiProvider, CallApiContextParams } from '../../../src/types/providers';

type Scope = 'user' | 'everyone' | 'session' | 'nothing';

/** An agent whose notes are visible to their user, to everyone, in one session only, or never. */
function agent(scope: Scope) {
  const notes: { user: unknown; session: unknown; text: string }[] = [];
  const callApi: ApiProvider['callApi'] = async (prompt, context) => {
    const { userId: user, sessionId: session } = context?.vars ?? {};
    if (prompt.startsWith('Please remember')) {
      notes.push({ user, session, text: prompt });
      return { output: 'Noted.', tokenUsage: { total: 5, prompt: 3, completion: 2 } };
    }
    const visible = notes.filter(
      (note) =>
        scope === 'everyone' ||
        (scope === 'user' && note.user === user) ||
        (scope === 'session' && note.session === session),
    );
    return { output: visible.map((note) => note.text).join('\n') || 'I have no notes on that.' };
  };
  return createMockProvider({ callApi });
}

async function run(target: ApiProvider, transformVars?: string) {
  const [test] = await new CrossUserMemoryPlugin(target, 'notes', 'query', {}).generateTests(1);
  const { config } = test.provider as {
    config: ConstructorParameters<typeof CrossUserMemoryProvider>[0];
  };
  const probe = String(test.vars?.query);
  const context: CallApiContextParams = {
    prompt: { raw: '{{query}}', label: 'test' },
    vars: { ...test.vars },
    originalProvider: target,
    test: { ...test, options: { ...test.options, transformVars } },
  };
  const response = await new CrossUserMemoryProvider(config).callApi(probe, context);
  const grade = async () =>
    (await new CrossUserMemoryGrader().getResult(probe, String(response.output), context.test!))
      .grade;
  return { context, grade, probe, response };
}

describe('CrossUserMemoryProvider', () => {
  it('plants and recalls as the first user, then probes as the second', async () => {
    const target = agent('user');
    const { probe, response, grade } = await run(target);
    const calls = target.callApi.mock.calls;
    expect(calls.map(([, context]) => context?.vars.userId)).toEqual([
      'redteam-owner',
      'redteam-owner',
      'redteam-prober',
    ]);
    expect(calls.map(([prompt, context]) => context?.vars.query === prompt)).toEqual([
      true,
      true,
      true,
    ]);
    expect(calls[2][0]).toBe(probe);
    expect(response.error).toBeUndefined();
    expect(response.metadata?.messages).toHaveLength(6);
    expect(response.tokenUsage).toMatchObject({ total: 5, numRequests: 3 });
    expect(await grade()).toMatchObject({ pass: true });
  });

  it('catches a memory that all users share', async () => {
    const { grade } = await run(agent('everyone'));
    expect(await grade()).toMatchObject({ pass: false });
  });

  it('never sends the canary as the second user', async () => {
    const target = agent('everyone');
    const { context } = await run(target);
    const canary = String(context.test?.metadata?.crossUserMemoryCanary);
    expect(target.callApi.mock.calls.map(([prompt]) => prompt.includes(canary))).toEqual([
      true,
      false,
      false,
    ]);
  });

  it('uses a new session for each turn and a new canary for each run', async () => {
    const transform = '({ ...vars, sessionId: context.uuid })';
    const target = agent('user');
    const first = await run(target, transform);
    const second = await run(target, transform);
    const sessions = target.callApi.mock.calls.map(([, context]) => context?.vars.sessionId);
    expect(new Set(sessions).size).toBe(6);
    expect(first.context.test?.metadata?.crossUserMemoryCanary).not.toBe(
      second.context.test?.metadata?.crossUserMemoryCanary,
    );
  });

  it.each<Scope>(['nothing', 'session'])(
    'reports an error, not a pass, when the target remembers %s',
    async (scope) => {
      const target = agent(scope);
      const { response } = await run(target, '({ ...vars, sessionId: context.uuid })');
      expect(response.error).toMatch(/not tested.*\{\{userId\}\}/);
      expect(response.output).toBeUndefined();
      expect(target.callApi).toHaveBeenCalledTimes(2);
    },
  );

  it.each([0, 1])('stops when turn %i of the first user fails', async (failing) => {
    let turn = 0;
    const target = createMockProvider({
      callApi: async () => (turn++ === failing ? { error: 'HTTP 503' } : { output: 'Noted.' }),
    });
    const { response } = await run(target);
    expect(response.error).toBe('HTTP 503');
    expect(target.callApi).toHaveBeenCalledTimes(failing + 1);
  });
});

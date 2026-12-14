export type Family = 'openai' | 'anthropic' | 'ollama';
export type Provider = { id: string; family: Family; base_url: string | null; has_key: boolean };
export type ProviderEdit = Omit<Provider, 'has_key'> & { op: 'create' | 'update'; api_key?: string };
export type Entry = {
  provider_id: string; model: string; api?: 'chat_completions' | 'responses';
  context_window_tokens?: number; max_output_tokens?: number;
  compaction_reserve_tokens?: number; compaction_keep_recent_tokens?: number; compaction_summary_output_tokens?: number;
  thinking?: { supported_levels: string[]; default_level: string };
  request?: { timeout_seconds?: number; sdk_max_retries?: number; stream_chunk_timeout_seconds?: number;
    tool_stream?: boolean; reasoning_summary?: string; prompt_cache?: { retention?: string } };
  profile?: { image_inputs?: boolean; reasoning_output?: string; memory_output?: string;
    prompt_cache?: false | { protocol: string; retentions: string[] } };
};
export type Model = { id: string; entry: Entry };
export type Change = { model?: Model & { op: 'create' | 'update' }; provider?: ProviderEdit; make_default?: boolean };
export type Snapshot = { state: 'missing' | 'ready'; revision: string; default_model_id: string | null; models: Model[]; providers: Provider[] };
export type Action = 'save' | 'test';
export type Command = { revision: string; change: Change; test_model_id?: string };
export type TestResult = { request_id: string; outcome: 'passed' | 'inconclusive' | 'failed'; reason: string; elapsed_ms: number };
export type SaveResult = { request_id: string; revision: string; applied: true; warning?: string };
type Receipt = { state: 'running' | 'finished'; request_id: string; result?: TestResult | SaveResult;
  error?: { code: string; reason?: string } };
const path = '/models/config';

export class ModelSettingsApi {
  constructor(private response: (path: string, init?: RequestInit) => Promise<Response>) {}
  async read(signal?: AbortSignal): Promise<Snapshot> {
    return (await this.response(path, { signal })).json();
  }
  async submit(action: Action, requestId: string, command: Command): Promise<SaveResult | TestResult> {
    return (await this.response(path + '/' + action,
      { method: 'POST', body: JSON.stringify({ ...command, request_id: requestId }) })).json();
  }
  async lookup(action: Action, requestId: string, signal: AbortSignal): Promise<Receipt> {
    return (await this.response(path + '/requests/' + action + '/' + encodeURIComponent(requestId), { signal })).json();
  }
}

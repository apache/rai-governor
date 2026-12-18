// Plain models that keep a conversation: not deployed agents, and not the
// OpenAI "responses" style, which is sent only the last message.
export function discussModels(providers) {
  const out = [];
  Object.entries(providers || {}).forEach(([provider, cfg]) => {
    if (provider === 'gofannon') return;
    Object.entries(cfg?.models || {}).forEach(([model, m]) => {
      if (m?.api_style === 'responses') return;
      out.push(`${provider}/${model}`);
    });
  });
  return out;
}

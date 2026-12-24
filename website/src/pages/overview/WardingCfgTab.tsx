import { useState, useEffect, useRef, type ReactNode } from 'react'
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query'
import { Check, Bot, FolderOpen, Brain, Settings, Lock, Flame } from 'lucide-react'
import { api } from '../../api/client'
import { Card, CardTitle, Badge, EmptyState } from '../../components/ui'
import ErrorNotice from '../../components/ErrorNotice'
import InfoTip from '../../components/InfoTip'
import SimpleSelect from '../../components/SimpleSelect'
import { useProvider } from '../../providers'

import type { WardingAgent } from '../../components/AgentSelector'

import { i18nT } from '../../i18n/t'
import { showInRoster } from '../../lib/agentRoster'
import { useImeGuard } from '../../hooks/useImeGuard'
type WardingAgentCfg = Omit<WardingAgent, 'name'>
interface WorkspaceCfg { dir: string }
interface MemoryStoreCfg { description: string; embedding_provider: string }
interface WardingCfg {
  agents: Record<string, WardingAgentCfg>
  default_agent: string
  workspaces: Record<string, WorkspaceCfg>
  default_workspace: string
  memory_stores: Record<string, MemoryStoreCfg>
  default_memory_store: string
  agent: { default_agent: string; provider: string; model: string; approval_mode: string; sandbox: string; subagent_max_turns?: number; max_subagents?: number; subagent_auto_max?: number; conductor_skill?: boolean; tool_search?: boolean; max_channels: number; max_channel_agents: number; enforce_denied_commands: string }
  session: { timeout_secs: number; pool_size: number; pool_agent: string; pool_ttl_secs: number }
  memory: { embedding_provider: string }
  auto_update: boolean
}

function Tag({ children, active }: { children: React.ReactNode; active?: boolean }) {
  return <span className={`px-1.5 py-[1px] rounded text-[12px] font-mono ${active ? 'bg-accent/15 text-accent border border-accent/30' : 'bg-bg-elevated text-muted border border-border'}`}>{children}</span>
}

function UsedByTags({ names }: { names: string[] }) {
  return <div className="flex gap-1 flex-wrap">{names.length > 0 ? names.map(n => <Tag key={n} active>{n}</Tag>) : <span className="text-muted text-[13px]">—</span>}</div>
}

const rowCls = "flex justify-between items-center gap-3 py-1.5 border-b border-border text-sm"
const inputCls = "h-7 min-w-[120px] bg-bg-elevated border border-border rounded-md px-2 py-0.5 text-[13px] font-mono text-text focus-visible:border-accent focus:outline-none"
const readonlyCls = "flex justify-between items-center gap-3 py-1.5 border-b border-border text-sm bg-bg-elevated/30 rounded px-1 -mx-1"

function useDirtyTrack<T>(value: T) {
  const [ok, setOk] = useState(false)
  const dirty = useRef(false)
  useEffect(() => { if (dirty.current) { setOk(true); dirty.current = false; const t = setTimeout(() => setOk(false), 2000); return () => clearTimeout(t) } }, [value])
  const markDirty = () => { dirty.current = true }
  return { ok, markDirty }
}

function CfgRow({ label, hint, ok, children }: { label: string; hint?: string; ok: boolean; children: React.ReactNode }) {
  return (
    <div className={rowCls}>
      <span className="text-muted inline-flex items-center gap-1">{label} {hint && <InfoTip text={hint} />}</span>
      <div className="flex items-center gap-1.5">
        {children}
        {ok && <span className="text-ok text-[11px]"><Check className="lucide-inline" /></span>}
      </div>
    </div>
  )
}

function CfgSelect({ label, path, value, options, hint, labels, onSave }: { label: string; path: string; value: string; options: string[]; hint?: string; labels?: Record<string, string>; onSave: (p: string, v: string) => void }) {
  const [local, setLocal] = useState(value)
  const { ok, markDirty } = useDirtyTrack(value)
  useEffect(() => { setLocal(value) }, [value])
  return (
    <CfgRow label={label} hint={hint} ok={ok}>
      {/* The trigger is a <button>, so the row's visible label is threaded in
          as the accessible name (matches CfgNumber's aria-label={label}).
          `className` restores this table's compact geometry: the shared trigger
          defaults to `px-3 py-2 text-sm`, which is ~10px taller than the `h-7
          text-[13px]` control it replaced and would grow every row. */}
      <SimpleSelect
        aria-label={label}
        className="h-7 px-2 py-0.5 text-[13px] font-mono"
        style={{ minWidth: 120 }}
        options={options}
        optionLabels={options.map(o => labels?.[o] ?? o)}
        value={local}
        onChange={v => { markDirty(); setLocal(v); onSave(path, v) }}
      />
    </CfgRow>
  )
}

function CfgNumber({ label, path, value, suffix, min, max, hint, onSave }: { label: string; path: string; value: number; suffix?: string; min?: number; max?: number; hint?: string; onSave: (p: string, v: number) => void }) {
  const ime = useImeGuard()
  const [local, setLocal] = useState(String(value))
  const { ok, markDirty } = useDirtyTrack(value)
  const [err, setErr] = useState('')
  useEffect(() => { setLocal(String(value)); setErr('') }, [value])
  const commit = () => {
    const n = parseInt(local)
    if (isNaN(n)) { setErr('invalid'); return }
    if (min !== undefined && n < min) { setErr(`min ${min}`); return }
    if (max !== undefined && n > max) { setErr(`max ${max}`); return }
    if (n !== value) { markDirty(); setErr(''); onSave(path, n) }
  }
  return (
    <CfgRow label={label} hint={hint} ok={ok && !err}>
      <input type="number" aria-label={label} min={min} max={max} placeholder={min !== undefined && max !== undefined ? `${min}–${max}` : undefined}
        className={`${inputCls} text-right ${err ? 'border-danger' : ''}`}
        value={local}
        onChange={e => { setLocal(e.target.value); setErr('') }}
        {...ime.bindEnter({ onEnter: commit, onBlur: commit })}
      />
      {suffix && <span className="text-muted text-[12px]">{suffix}</span>}
      {err && <span className="text-danger text-[11px]">{err}</span>}
    </CfgRow>
  )
}

function CfgToggle({ label, path, value, hint, onSave }: { label: string; path: string; value: boolean; hint?: string; onSave: (p: string, v: boolean) => void }) {
  const [local, setLocal] = useState(value)
  const { ok, markDirty } = useDirtyTrack(value)
  useEffect(() => { setLocal(value) }, [value])
  return (
    <CfgRow label={label} hint={hint} ok={ok}>
      <button className={`h-7 min-w-[120px] px-2 py-0.5 rounded text-[13px] font-mono ${local ? 'bg-ok/15 text-ok border border-ok/30' : 'bg-bg-elevated text-muted border border-border'}`} onClick={() => { markDirty(); const v = !local; setLocal(v); onSave(path, v) }}>
        {local ? 'on' : 'off'}
      </button>
    </CfgRow>
  )
}

export default function WardingCfgTab() {
  const provider = useProvider()
  const queryClient = useQueryClient()
  const { data: cfg = null, error: queryErr } = useQuery<WardingCfg>({
    queryKey: ['wardingConfig'],
    queryFn: () => api.wardingConfig(),
  })
  const err = queryErr ? (queryErr instanceof Error ? queryErr.message : String(queryErr)) : ''
  const [saveErr, setSaveErr] = useState('')
  const [rev, setRev] = useState(0)

  const reqId = useRef(0)

  const patchMut = useMutation({
    mutationFn: ({ path, value }: { path: string; value: unknown }) => api.patchConfig(path, value),
    onSuccess: (updated) => { queryClient.setQueryData(['wardingConfig'], updated) },
    onError: (e: Error) => {
      setSaveErr(e.message)
      setTimeout(() => setSaveErr(''), 4000)
      queryClient.invalidateQueries({ queryKey: ['wardingConfig'] })
      setRev(r => r + 1)
    },
  })

  const save = (path: string, value: unknown) => {
    ++reqId.current
    patchMut.mutate({ path, value })
  }

  if (err) return <Card><ErrorNotice message={err} askAgent /></Card>
  if (!cfg) return <Card><div className="skeleton h-40 rounded" /></Card>

  const bindings = Object.entries(cfg.agents)
  const agents = bindings.filter(([name, agent]) => showInRoster(name, agent, cfg.default_agent))
  // Hidden templates still own resources. Keep their original IDs for selection and saving.
  const labels: Record<string, string> = {}
  for (const [name, agent] of bindings) {
    if (!showInRoster(name, agent, cfg.default_agent)) {
      const role = name.replace(/^[^-_]+[-_]?/, '')
      labels[name] = [i18nT('components.appstore.types.built_in'), role].filter(Boolean).join(' · ')
    }
  }
  const workspaces = Object.entries(cfg.workspaces)
  const stores = Object.entries(cfg.memory_stores)

  return (
    <>
      {/* Agents */}
      <Card>
        <CardTitle><Bot className="lucide-inline" /> {i18nT('pages.overview.wardingCfgTab.warding_agents')} <InfoTip text={i18nT('pages.overview.wardingCfgTab.named_agent_definitions', { label: provider.labels.agentTemplateField.toLowerCase() })} /></CardTitle>
        {agents.length === 0 ? (
          <EmptyState icon={<Bot className="lucide-inline" />} title={i18nT('pages.overview.wardingCfgTab.no_agents_defined')} subtitle={i18nT('pages.overview.wardingCfgTab.using_legacy_mode_agent_default_agent_as_agent_t')} />
        ) : (
          <table className="w-full border-collapse table-striped">
            <thead>
              <tr>
                <th className="text-left text-muted text-[12px] uppercase tracking-[.04em] px-2.5 py-2 border-b border-border font-medium">{i18nT('pages.overview.wardingCfgTab.name')}</th>
                <th className="text-left text-muted text-[12px] uppercase tracking-[.04em] px-2.5 py-2 border-b border-border font-medium">{provider.labels.agentTemplateField}</th>
                <th className="text-left text-muted text-[12px] uppercase tracking-[.04em] px-2.5 py-2 border-b border-border font-medium">{i18nT('pages.overview.wardingCfgTab.workspace')}</th>
                <th className="text-left text-muted text-[12px] uppercase tracking-[.04em] px-2.5 py-2 border-b border-border font-medium">{i18nT('pages.overview.wardingCfgTab.memory_store')}</th>
              </tr>
            </thead>
            <tbody>
              {agents.map(([name, a]) => (
                <tr key={name}>
                  <td className="px-2.5 py-2 text-sm text-text font-medium">
                    {name} {name === cfg.default_agent && <Badge variant="activity">{i18nT('pages.overview.wardingCfgTab.default')}</Badge>}
                  </td>
                  <td className="px-2.5 py-2 text-[13px] font-mono text-muted">{a.kiro_agent || '—'}</td>
                  <td className="px-2.5 py-2 text-[13px] font-mono text-muted">{a.workspace}</td>
                  <td className="px-2.5 py-2 text-[13px] font-mono text-muted">{a.memory_store}</td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
      </Card>

      {/* Workspaces */}
      <Card>
        <CardTitle><FolderOpen className="lucide-inline" /> {i18nT('pages.overview.wardingCfgTab.workspaces')} <InfoTip text={i18nT('pages.overview.wardingCfgTab.named_workspace_directories_each_agent_binds_to')} /></CardTitle>
        <table className="w-full border-collapse table-striped">
          <thead>
            <tr>
              <th className="text-left text-muted text-[12px] uppercase tracking-[.04em] px-2.5 py-2 border-b border-border font-medium">{i18nT('pages.overview.wardingCfgTab.name')}</th>
              <th className="text-left text-muted text-[12px] uppercase tracking-[.04em] px-2.5 py-2 border-b border-border font-medium">{i18nT('pages.overview.wardingCfgTab.directory')}</th>
              <th className="text-left text-muted text-[12px] uppercase tracking-[.04em] px-2.5 py-2 border-b border-border font-medium">{i18nT('pages.overview.wardingCfgTab.used_by')}</th>
            </tr>
          </thead>
          <tbody>
            {workspaces.map(([name, ws]) => {
              const usedBy = bindings.filter(([, a]) => a.workspace === name).map(([n]) => labels[n] ?? n)
              return (
                <tr key={name}>
                  <td className="px-2.5 py-2 text-sm text-text font-medium">
                    {name} {name === cfg.default_workspace && <Badge variant="ok">{i18nT('pages.overview.wardingCfgTab.default')}</Badge>}
                  </td>
                  <td className="px-2.5 py-2 text-[13px] font-mono text-muted">{ws.dir}</td>
                  <td className="px-2.5 py-2"><UsedByTags names={usedBy} /></td>
                </tr>
              )
            })}
          </tbody>
        </table>
      </Card>

      {/* Memory Stores */}
      <Card>
        <CardTitle><Brain className="lucide-inline" /> {i18nT('pages.overview.wardingCfgTab.memory_stores')} <InfoTip text={i18nT('pages.overview.wardingCfgTab.named_memory_stores_with_optional_per_store_embe')} /></CardTitle>
        {stores.length === 0 ? (
          <EmptyState icon={<Brain className="lucide-inline" />} title={i18nT('pages.overview.wardingCfgTab.no_memory_stores')} subtitle={i18nT('pages.overview.wardingCfgTab.using_global_memory_settings')} />
        ) : (
          <table className="w-full border-collapse table-striped">
            <thead>
              <tr>
                <th className="text-left text-muted text-[12px] uppercase tracking-[.04em] px-2.5 py-2 border-b border-border font-medium">{i18nT('pages.overview.wardingCfgTab.name')}</th>
                <th className="text-left text-muted text-[12px] uppercase tracking-[.04em] px-2.5 py-2 border-b border-border font-medium">{i18nT('pages.overview.wardingCfgTab.description')}</th>
                <th className="text-left text-muted text-[12px] uppercase tracking-[.04em] px-2.5 py-2 border-b border-border font-medium">{i18nT('pages.overview.wardingCfgTab.embedding')}</th>
                <th className="text-left text-muted text-[12px] uppercase tracking-[.04em] px-2.5 py-2 border-b border-border font-medium">{i18nT('pages.overview.wardingCfgTab.used_by')}</th>
              </tr>
            </thead>
            <tbody>
              {stores.map(([name, ms]) => {
                const usedBy = bindings.filter(([, a]) => a.memory_store === name).map(([n]) => labels[n] ?? n)
                return (
                  <tr key={name}>
                    <td className="px-2.5 py-2 text-sm text-text font-medium">
                      {name} {name === cfg.default_memory_store && <Badge variant="ok">{i18nT('pages.overview.wardingCfgTab.default')}</Badge>}
                    </td>
                    <td className="px-2.5 py-2 text-[13px] text-muted">{ms.description || '—'}</td>
                    <td className="px-2.5 py-2 text-[13px] font-mono text-muted">{ms.embedding_provider || <span className="italic">{i18nT('pages.overview.wardingCfgTab.inherited_provider', { provider: cfg.memory.embedding_provider })}</span>}</td>
                    <td className="px-2.5 py-2"><UsedByTags names={usedBy} /></td>
                  </tr>
                )
              })}
            </tbody>
          </table>
        )}
      </Card>

      {/* Subagent Settings */}
      <SubagentSettings cfg={cfg} onSaved={() => queryClient.invalidateQueries({ queryKey: ['wardingConfig'] })} />

      {/* Warm Pool */}
      {provider.capabilities.warmPool && (
      <Card>
        <CardTitle><Flame className="lucide-inline" /> {i18nT('pages.overview.wardingCfgTab.warm_pool')} <InfoTip text={i18nT('pages.overview.wardingCfgTab.restart_required_to_apply_changes', { description: provider.labels.warmPoolDescription })} /></CardTitle>
        {saveErr && <p className="text-danger text-[13px] mb-2">{saveErr}</p>}
        <div className="grid grid-cols-2 gap-x-6 gap-y-2 max-[600px]:grid-cols-1">
          <CfgNumber key={`poolsize-${rev}`} label={i18nT('pages.overview.wardingCfgTab.pool_size')} path="session.pool_size" value={cfg.session.pool_size ?? 0} min={0} max={10} hint={i18nT('pages.overview.wardingCfgTab.number_of_pre_spawned_processes_0_disables_resta')} onSave={save} />
          <CfgSelect key={`poolagent-${rev}`} label={i18nT('pages.overview.wardingCfgTab.pool_agent')} path="session.pool_agent" value={cfg.session.pool_agent ?? ''} options={['', ...Object.keys(cfg.agents)]} labels={{...labels, '': `(${cfg.default_agent || i18nT('pages.overview.wardingCfgTab.default_agent')})`}} hint={i18nT('pages.overview.wardingCfgTab.agent_for_pool_processes_empty_uses_default_agen')} onSave={save} />
          <CfgNumber key={`poolttl-${rev}`} label={i18nT('pages.overview.wardingCfgTab.pool_ttl')} path="session.pool_ttl_secs" value={cfg.session.pool_ttl_secs} suffix="s" min={0} max={7200} hint={i18nT('pages.overview.wardingCfgTab.max_age_for_pooled_processes_0_disables_expiry_r')} onSave={save} />
        </div>
      </Card>
      )}

      {/* Quick Info */}
      <Card>
        <CardTitle><Settings className="lucide-inline" /> {i18nT('pages.overview.wardingCfgTab.config_summary')}</CardTitle>
        {saveErr && <p className="text-danger text-[13px] mb-2">{saveErr}</p>}
        <div className="grid grid-cols-2 gap-x-6 gap-y-2 max-[600px]:grid-cols-1">
          <div className={readonlyCls}><span className="text-muted"><Lock className="lucide-inline" /> {i18nT('pages.overview.wardingCfgTab.provider')}</span><span className="text-text font-mono text-[13px]">{cfg.agent.provider}</span></div>
          <CfgSelect key={`approval-${rev}`} label={i18nT('pages.overview.wardingCfgTab.approval_mode')} path="agent.approval_mode" value={cfg.agent.approval_mode} options={['auto', 'interactive']} hint={i18nT('pages.overview.wardingCfgTab.immediate_auto_approves_all_tools_interactive_as')} onSave={save} />
          <CfgNumber key={`timeout-${rev}`} label={i18nT('pages.overview.wardingCfgTab.session_timeout')} path="session.timeout_secs" value={cfg.session.timeout_secs} suffix="s" min={60} max={86400} hint={i18nT('pages.overview.wardingCfgTab.takes_effect_on_next_session_range_60_86400s')} onSave={save} />
          <CfgSelect key={`sandbox-${rev}`} label={i18nT('pages.overview.wardingCfgTab.sandbox')} path="agent.sandbox" value={cfg.agent.sandbox} options={['auto', 'off']} hint={i18nT('pages.overview.wardingCfgTab.immediate_auto_enables_sandbox_for_untrusted_too')} onSave={save} />
          <CfgSelect key={`enforce-${rev}`} label={i18nT('pages.overview.wardingCfgTab.enforce_denied_commands')} path="agent.enforce_denied_commands" value={cfg.agent.enforce_denied_commands ?? 'all'} options={['all', 'warding']} hint={i18nT('pages.overview.wardingCfgTab.immediate_all_enforces_on_every_agent_warding_o')} onSave={save} />
          <div className={readonlyCls}><span className="text-muted"><Lock className="lucide-inline" /> {i18nT('pages.overview.wardingCfgTab.embedding_provider')}</span><span className="text-text font-mono text-[13px]">{cfg.memory.embedding_provider}</span></div>
          <CfgToggle key={`autoupdate-${rev}`} label={i18nT('pages.overview.wardingCfgTab.auto_update')} path="auto_update" value={cfg.auto_update} hint={i18nT('pages.overview.wardingCfgTab.next_update_check_cycle')} onSave={save} />
          <CfgToggle key={`toolsearch-${rev}`} label={i18nT('pages.overview.wardingCfgTab.mcp_tool_search')} path="agent.tool_search" value={cfg.agent.tool_search ?? true} hint={i18nT('pages.overview.wardingCfgTab.enable_dynamic_mcp_tool_discovery_via_kiro_cli_t')} onSave={save} />
          <div className={readonlyCls}><span className="text-muted">{i18nT('pages.overview.wardingCfgTab.max_channels')}</span><span className="text-text font-mono text-[13px]">{cfg.agent.max_channels}</span></div>
          <div className={readonlyCls}><span className="text-muted">{i18nT('pages.overview.wardingCfgTab.max_channel_agents')}</span><span className="text-text font-mono text-[13px]">{cfg.agent.max_channel_agents}</span></div>
        </div>
      </Card>
    </>
  )
}

function SubagentSettings({ cfg, onSaved }: { cfg: WardingCfg; onSaved: () => void }) {
  const [maxTurns, setMaxTurns] = useState(cfg.agent.subagent_max_turns ?? 100)
  const [maxSubs, setMaxSubs] = useState(cfg.agent.max_subagents ?? 3)
  const [autoMax, setAutoMax] = useState(cfg.agent.subagent_auto_max ?? 16)
  const hardCap = autoMax
  const [conductor, setConductor] = useState(cfg.agent.conductor_skill ?? false)
  const [saving, setSaving] = useState(false)
  const [msg, setMsg] = useState<ReactNode>('')
  const [msgOk, setMsgOk] = useState(false)

  useEffect(() => {
    setMaxTurns(cfg.agent.subagent_max_turns ?? 100)
    setMaxSubs(cfg.agent.max_subagents ?? 3)
    setAutoMax(cfg.agent.subagent_auto_max ?? 16)
    setConductor(cfg.agent.conductor_skill ?? false)
  }, [cfg])

  const dirty = maxTurns !== (cfg.agent.subagent_max_turns ?? 100) || maxSubs !== (cfg.agent.max_subagents ?? 3) || autoMax !== (cfg.agent.subagent_auto_max ?? 16) || conductor !== (cfg.agent.conductor_skill ?? false)

  const save = async () => {
    setSaving(true); setMsg('')
    try {
      const res = await api.saveWardingConfig({ subagent_max_turns: maxTurns, max_subagents: maxSubs, subagent_auto_max: autoMax, conductor_skill: conductor })
      if (res.error) { setMsg(res.error); setMsgOk(false) } else { setMsg(<><Check className="lucide-inline" /> {i18nT('pages.overview.wardingCfgTab.saved')}</>); setMsgOk(true); onSaved() }
    } catch (e) { setMsg(e instanceof Error ? e.message : String(e)); setMsgOk(false) }
    finally { setSaving(false) }
  }

  return (
    <Card>
      <CardTitle><Bot className="lucide-inline" /> {i18nT('pages.overview.wardingCfgTab.subagent_settings')} <InfoTip text={i18nT('pages.overview.wardingCfgTab.controls_how_many_subagents_can_run_concurrently')} /></CardTitle>
      <div className="grid grid-cols-2 gap-x-6 gap-y-3 max-[600px]:grid-cols-1">
        {/* label-has-for flags a label whose only control is a <button>; the
            toggle button is self-labeling (its text is the value) and the label
            wrapper only extends the click target to the row text — intentional. */}
        {/* eslint-disable-next-line jsx-a11y/label-has-for */}
        <label htmlFor="subagent-orchestrator-mode" className="flex justify-between items-center gap-3 py-1.5 border-b border-border text-sm">
          <span className="text-muted inline-flex items-center gap-1">{i18nT('pages.overview.wardingCfgTab.orchestrator_mode')} <InfoTip text={i18nT('pages.overview.wardingCfgTab.enable_conductor_skill_for_multi_agent_orchestra')} /></span>
          <button id="subagent-orchestrator-mode" aria-label={i18nT('pages.overview.wardingCfgTab.orchestrator_mode')} onClick={() => setConductor(!conductor)}
            className={`px-3 py-1 rounded text-[13px] font-medium border cursor-pointer transition-all ${conductor ? 'bg-accent/10 border-accent text-accent' : 'bg-transparent border-border text-muted'}`}>
            {conductor ? i18nT('pages.overview.wardingCfgTab.enabled') : i18nT('pages.overview.wardingCfgTab.disabled')}
          </button>
        </label>
        <label htmlFor="subagent-max-turns" className="flex justify-between items-center gap-3 py-1.5 border-b border-border text-sm">
          <span className="text-muted inline-flex items-center gap-1">{i18nT('pages.overview.wardingCfgTab.max_turns_per_subagent')} <InfoTip text={i18nT('pages.overview.wardingCfgTab.tool_call_budget_per_subagent_1_200_default_100')} /></span>
          <input id="subagent-max-turns" aria-label={i18nT('pages.overview.wardingCfgTab.max_turns_per_subagent')} type="number" min={1} max={200} value={maxTurns} onChange={e => setMaxTurns(parseInt(e.target.value) || 1)}
            className="w-20 px-2 py-1 rounded border border-border bg-bg-elevated text-text font-mono text-[13px] text-right" />
        </label>
        <label htmlFor="subagent-max-concurrent" className="flex justify-between items-center gap-3 py-1.5 border-b border-border text-sm">
          <span className="text-muted inline-flex items-center gap-1">{i18nT('pages.overview.wardingCfgTab.max_concurrent_subagents')} <InfoTip text={i18nT('pages.overview.wardingCfgTab.maximum_subagents_running_at_once', { cap: hardCap })} /></span>
          <span className="inline-flex items-center gap-2">
            {maxSubs === 0 && <span className="text-[11px] text-muted">{i18nT('pages.overview.wardingCfgTab.auto')}</span>}
            <input id="subagent-max-concurrent" aria-label={i18nT('pages.overview.wardingCfgTab.max_concurrent_subagents')} type="number" min={0} max={hardCap} value={maxSubs} onChange={e => { const v = parseInt(e.target.value); setMaxSubs(Number.isNaN(v) ? 0 : Math.max(0, v)) }}
              className="w-20 px-2 py-1 rounded border border-border bg-bg-elevated text-text font-mono text-[13px] text-right" />
          </span>
        </label>
        {maxSubs === 0 && (
          <label htmlFor="subagent-auto-size-max" className="flex justify-between items-center gap-3 py-1.5 border-b border-border text-sm">
            <span className="text-muted inline-flex items-center gap-1">{i18nT('pages.overview.wardingCfgTab.auto_size_max')} <InfoTip text={i18nT('pages.overview.wardingCfgTab.ceiling_on_the_auto_sized_concurrent_subagent_co')} /></span>
            <input id="subagent-auto-size-max" aria-label={i18nT('pages.overview.wardingCfgTab.auto_size_max')} type="number" min={1} max={64} value={autoMax} onChange={e => { const v = parseInt(e.target.value); setAutoMax(Number.isNaN(v) ? 1 : Math.min(64, Math.max(1, v))) }}
              className="w-20 px-2 py-1 rounded border border-border bg-bg-elevated text-text font-mono text-[13px] text-right" />
          </label>
        )}
      </div>
      <div className="flex items-center gap-3 mt-3">
        <button onClick={save} disabled={!dirty || saving}
          className="px-3 py-1.5 rounded text-sm font-medium bg-accent text-accent-fg hover:bg-accent/90 disabled:opacity-40 disabled:cursor-not-allowed">
          {saving ? i18nT('pages.overview.wardingCfgTab.saving') : i18nT('pages.overview.wardingCfgTab.save')}
        </button>
        {msg && <span className={`text-[13px] ${msgOk ? 'text-ok' : 'text-danger'}`}>{msg}</span>}
      </div>
    </Card>
  )
}

import React, { useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import {
  ActivityIcon, ArrowsClockwiseIcon, BellIcon, ChartLineUpIcon, CheckCircleIcon, CircleDashedIcon,
  ClockIcon, DesktopTowerIcon, DownloadSimpleIcon, GaugeIcon, GlobeHemisphereWestIcon,
  MagnifyingGlassIcon, MinusCircleIcon, MoonIcon, PencilSimpleIcon, PlusIcon, PulseIcon,
  ShieldCheckIcon, SquaresFourIcon, SunIcon, TrashIcon, WarningCircleIcon, WifiHighIcon,
  XCircleIcon, XIcon,
} from '@phosphor-icons/react';
import { Area, AreaChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts';
import '@fontsource-variable/geist';
import './styles.css';

const status = {
  online: ['good', 'Online', CheckCircleIcon], offline: ['bad', 'Sem resposta', XCircleIcon],
  partial: ['warn', 'Perda parcial', MinusCircleIcon], error: ['warn', 'Erro na medição', WarningCircleIcon],
  pending: ['muted', 'Aguardando', ClockIcon], reachable: ['good', 'Visto recentemente', CheckCircleIcon],
  cached: ['muted', 'Em cache', ClockIcon], associated: ['good', 'Wi-Fi conectado', WifiHighIcon],
  lease: ['muted', 'Concessão DHCP', ClockIcon],
  resolved: ['good', 'MAC resolvido', CheckCircleIcon],
};
const nav = [
  { id: 'overview', hash: 'visao-geral', label: 'Visão geral', Icon: SquaresFourIcon },
  { id: 'hosts', hash: 'hosts', label: 'Hosts', Icon: DesktopTowerIcon },
  { id: 'devices', hash: 'dispositivos', label: 'Dispositivos', Icon: WifiHighIcon },
  { id: 'alerts', hash: 'alertas', label: 'Alertas', Icon: BellIcon },
];
const timeFormat = new Intl.DateTimeFormat('pt-BR', { hour: '2-digit', minute: '2-digit' });
const dateTimeFormat = new Intl.DateTimeFormat('pt-BR', { dateStyle: 'short', timeStyle: 'short' });
const shortNumber = new Intl.NumberFormat('pt-BR', { maximumFractionDigits: 1 });
const axisNumber = new Intl.NumberFormat('pt-BR', { maximumFractionDigits: 2 });
const displayTime = (date) => date ? timeFormat.format(new Date(date)) : '—';
const valueWithUnit = (value, unit) => value == null ? '—' : shortNumber.format(value) + unit;
const currentPage = () => nav.find((item) => '#' + item.hash === location.hash)?.id || 'overview';
const searchKey = (value) => String(value ?? '').normalize('NFD').replace(/\p{Diacritic}/gu, '').toLowerCase();

async function api(path, options) {
  const response = await fetch('/api' + path, options);
  if (response.status === 204) return null;
  const result = await response.json();
  if (!response.ok) {
    const detail = result.detail;
    throw new Error(typeof detail === 'string' ? detail : detail?.[0]?.msg?.replace('Value error, ', '') || 'Não foi possível concluir a ação.');
  }
  return result;
}

function useApi(path, interval = 0) {
  const [state, setState] = useState({ path: '', data: null, error: '' });
  const [revision, setRevision] = useState(0);

  useEffect(() => {
    if (!path) return;
    let active = true;
    let timer;
    async function load() {
      try {
        const result = await api(path);
        if (active) setState({ path, data: result, error: '' });
      } catch (error) {
        if (active) setState((previous) => ({
          path, data: previous.path === path ? previous.data : null, error: error.message,
        }));
      } finally {
        if (active && interval) timer = setTimeout(load, interval);
      }
    }
    load();
    return () => { active = false; clearTimeout(timer); };
  }, [path, interval, revision]);

  const current = state.path === path ? state : { data: null, error: '' };
  return {
    ...current,
    reload: () => setRevision((value) => value + 1),
    replace: (data) => setState((previous) => ({
      path, data: typeof data === 'function' ? data(previous.data) : data, error: '',
    })),
  };
}

function Badge({ state }) {
  const [tone, label, Icon] = status[state] || status.pending;
  return <span className={'badge ' + tone}><Icon size={15} weight="bold" aria-hidden="true" />{label}</span>;
}

function SearchField({ label, value, onChange }) {
  return <label className="search-field">
    <MagnifyingGlassIcon size={17} aria-hidden="true" />
    <input type="search" aria-label={label} placeholder={label} value={value} onChange={(event) => onChange(event.target.value)} />
  </label>;
}

function Metric({ Icon, title, value, unit, note, accent }) {
  return <article className={'panel metric ' + (accent ? 'metric-accent' : '')}>
    <div className="metric-heading"><span className="metric-icon"><Icon size={19} /></span>{title}</div>
    <strong>{value}<small>{unit}</small></strong>
    <p>{note}</p>
  </article>;
}

function History({ hosts, selected, setSelected, history, hours, setHours }) {
  const [metric, setMetric] = useState('latency_ms');
  const isLatency = metric === 'latency_ms';
  const unit = isLatency ? ' ms' : '%';
  const records = history.data?.points.map((point) => ({
    ...point, time: new Date(point.checked_at).getTime(),
  })) || [];
  const valid = records.some((point) => point[metric] != null);
  const start = valid ? new Date(history.data.start).getTime() : 0;
  const end = valid ? new Date(history.data.end).getTime() : 1;
  const ticks = Array.from({ length: 5 }, (_, index) => start + (end - start) * index / 4);

  return <section className="panel chart-panel" aria-labelledby="history-title">
    <div className="section-head chart-head">
      <div><h2 id="history-title">Histórico de desempenho</h2><p>Medições ICMP do host selecionado</p></div>
      <div className="chart-tools">
      <select aria-label="Host do gráfico" value={selected ?? ''} disabled={!hosts.length} onChange={(event) => setSelected(Number(event.target.value))}>
        {!hosts.length && <option value="">Sem hosts</option>}
        {hosts.map((host) => <option key={host.id} value={host.id}>{host.name}</option>)}
      </select>
      {selected != null && <a className="button subtle" download href={`/api/hosts/${selected}/history.csv?hours=${hours}`} aria-label="Exportar histórico CSV" title="Exportar histórico CSV">
        <DownloadSimpleIcon size={17} /> <span>CSV</span>
      </a>}
      </div>
    </div>
    <div className="chart-controls">
      <div className="segmented" aria-label="Métrica">
        {[['latency_ms', 'Latência'], ['loss_pct', 'Perda']].map(([id, label]) =>
          <button key={id} aria-pressed={metric === id} onClick={() => setMetric(id)}>{label}</button>
        )}
      </div>
      <div className="segmented" aria-label="Período">
        {[1, 6, 24].map((item) =>
          <button key={item} aria-pressed={hours === item} onClick={() => setHours(item)}>{item}h</button>
        )}
      </div>
    </div>
    {valid ? <div className="plot" role="img" aria-label={isLatency ? 'Gráfico de latência em milissegundos' : 'Gráfico de perda em porcentagem'}>
      <ResponsiveContainer width="100%" height="100%" debounce={80}>
        <AreaChart data={records} margin={{ left: -12, right: 16, top: 12, bottom: 0 }}>
          <defs><linearGradient id="trace-fill" x1="0" y1="0" x2="0" y2="1">
            <stop offset="0%" stopColor="var(--trace)" stopOpacity={0.23} />
            <stop offset="100%" stopColor="var(--trace)" stopOpacity={0.01} />
          </linearGradient></defs>
          <CartesianGrid stroke="var(--border)" vertical={false} strokeDasharray="4 4" />
          <XAxis dataKey="time" type="number" scale="time" domain={[start, end]} ticks={ticks} tickFormatter={displayTime} axisLine={false} tickLine={false} tick={{ fill: 'var(--secondary)', fontSize: 12 }} />
          <YAxis domain={isLatency ? [0, 'auto'] : [0, 100]} tickFormatter={(n) => axisNumber.format(n) + (isLatency ? '' : '%')} axisLine={false} tickLine={false} tick={{ fill: 'var(--secondary)', fontSize: 12 }} />
          <Tooltip labelFormatter={displayTime} formatter={(n) => [valueWithUnit(n, unit), isLatency ? 'Latência' : 'Perda']}
            contentStyle={{ background: 'var(--surface)', border: '1px solid var(--border)', borderRadius: 10 }} />
          <Area type="monotone" dataKey={metric} stroke="var(--trace)" strokeWidth={2.5} fill="url(#trace-fill)" dot={records.filter((point) => point[metric] != null).length <= 12 ? { r: 3, fill: 'var(--trace)', strokeWidth: 0 } : false} isAnimationActive={false} />
        </AreaChart>
      </ResponsiveContainer>
    </div> : <div className="plot plot-empty">
      <div><ChartLineUpIcon size={28} /><strong>{history.error || 'Sem medições para exibir'}</strong>
        <p>{hosts.length ? 'Os dados aparecem após as verificações.' : 'Adicione um host para começar a coletar dados.'}</p></div>
    </div>}
  </section>;
}

function Availability({ activeHost, history }) {
  const availability = history.data?.icmp_uptime ?? null;
  const ringValue = Math.min(100, availability ?? 0);
  return <section className="panel availability">
    <div className="section-head"><div><h2>Disponibilidade</h2><p>{activeHost?.name || 'Nenhum host selecionado'}</p></div><ShieldCheckIcon className="section-icon" size={22} /></div>
    <div className="ring" style={{ '--progress': ringValue + '%' }}>
      <div><strong>{valueWithUnit(availability, '%')}</strong><span>ICMP</span></div>
    </div>
    <div className="availability-details">
      <div><span>Disponibilidade TCP</span><strong>{valueWithUnit(history.data?.tcp_uptime, '%')}</strong></div>
      <div className="tcp-progress" aria-hidden="true"><span style={{ width: (history.data?.tcp_uptime ?? 0) + '%' }} /></div>
      <div><span>Rodadas no período</span><strong>{history.data?.checks ?? '—'}</strong></div>
    </div>
  </section>;
}

function Empty({ Icon, title, detail, children }) {
  return <div className="empty"><span className="empty-icon"><Icon size={26} /></span><strong>{title}</strong><p>{detail}</p>{children}</div>;
}

function durationLabel(start, end) {
  const seconds = Math.max(0, Math.floor((end - new Date(start).getTime()) / 1000));
  const hours = Math.floor(seconds / 3600);
  const minutes = Math.floor(seconds / 60) % 60;
  if (hours) return hours + ' h ' + minutes + ' min';
  return minutes ? minutes + ' min ' + (seconds % 60) + ' s' : seconds + ' s';
}

function Alerts({ state, onSelect }) {
  const [filter, setFilter] = useState('all');
  const alerts = state.data?.alerts || [];
  const activeCount = alerts.filter((alert) => !alert.recovered_at).length;
  const visible = alerts.filter((alert) => filter === 'all' || Boolean(alert.recovered_at) === (filter === 'recovered'));
  const now = Date.now();
  return <section className="panel table-panel">
    <div className="section-head">
      <div><h2>Ocorrências TCP</h2><p>{state.data ? 'Queda após ' + state.data.threshold + ' falhas consecutivas. Recuperação na primeira conexão bem-sucedida.' : 'Histórico de quedas e recuperações dos serviços monitorados.'}</p></div>
      <BellIcon className="section-icon" size={22} />
    </div>
    {state.error && <p className="warning" role="alert">Não foi possível atualizar os alertas. {state.error}</p>}
    {state.data && <div className="table-tools">
      <div className="segmented" role="group" aria-label="Filtrar ocorrências TCP">
        {[['all', 'Todas'], ['active', 'Em aberto'], ['recovered', 'Recuperadas']].map(([key, label]) =>
          <button key={key} aria-pressed={filter === key} onClick={() => setFilter(key)}>{label}</button>)}
      </div>
      <span className="result-count">{activeCount} em aberto · {alerts.length - activeCount} recuperadas recentes</span>
    </div>}
    {visible.length > 0 ? <div className="table-scroll"><table>
      <thead><tr><th>Host e porta</th><th>Ocorrência</th><th>ICMP atual</th><th>Detectada em</th><th>Recuperada em</th><th>Duração do alerta</th></tr></thead>
      <tbody>{visible.map((alert) => <tr key={alert.id}>
        <td><button className="host-link" onClick={() => onSelect(alert.host_id)}>
          <span className="host-icon"><DesktopTowerIcon size={18} /></span>
          <span><strong>{alert.name}</strong><small>{alert.address} · TCP {alert.port}</small></span>
        </button></td>
        <td>{alert.recovered_at ? <span className="badge good"><CheckCircleIcon size={15} /> Recuperada</span> :
          <span className="badge bad"><WarningCircleIcon size={15} /> Em aberto</span>}</td>
        <td><Badge state={alert.icmp} /></td>
        <td>{dateTimeFormat.format(new Date(alert.opened_at))}</td>
        <td>{alert.recovered_at ? dateTimeFormat.format(new Date(alert.recovered_at)) : '—'}</td>
        <td>{durationLabel(alert.opened_at, alert.recovered_at ? new Date(alert.recovered_at).getTime() : now)}</td>
      </tr>)}</tbody>
    </table></div> : <Empty Icon={BellIcon} title={state.error && !state.data ? 'Alertas indisponíveis' :
      !state.data ? 'Carregando alertas' : alerts.length ? 'Nenhuma ocorrência neste filtro' : 'Nenhuma ocorrência registrada'}
      detail={state.data && !alerts.length ? 'Adicione um host com porta TCP para acompanhar quedas e recuperações.' : undefined} />}
  </section>;
}

function HostTable({ hosts, active, showActions, onSelect, onAdd, onLocal, onRemove, onRename, onCheck, checking, loading }) {
  const [query, setQuery] = useState('');
  const [filter, setFilter] = useState('');
  const term = searchKey(query.trim());
  const filtered = hosts.filter((host) => (
    (!filter || (host.icmp || 'pending') === filter) &&
      [host.name, host.address, host.port].some((value) => searchKey(value).includes(term))
  ));

  return <section className="panel table-panel">
    <div className="section-head">
      <div><h2>Hosts monitorados</h2><p>Última leitura de cada verificação</p></div>
      {!showActions && <a className="button subtle" href="#hosts">Gerenciar hosts</a>}
    </div>
    {showActions && hosts.length > 0 && <div className="table-tools">
      <SearchField label="Buscar por nome, IP ou porta" value={query} onChange={setQuery} />
      <select aria-label="Filtrar status ICMP" value={filter} onChange={(event) => setFilter(event.target.value)}>
        <option value="">Todos os status</option>
        {['online', 'offline', 'partial', 'error', 'pending'].map((key) => <option key={key} value={key}>{status[key][1]}</option>)}
      </select>
      <span className="result-count">{filtered.length} de {hosts.length} hosts</span>
    </div>}
    {loading ? <Empty Icon={CircleDashedIcon} title="Carregando hosts" /> : !hosts.length ?
      <Empty Icon={DesktopTowerIcon} title="Nenhum host monitorado" detail="Cadastre um IP ou domínio para iniciar a coleta.">
        <div className="empty-actions"><button className="button" onClick={onAdd}>Adicionar host</button>
          <button className="button subtle" onClick={onLocal}>Usar computador local</button></div>
      </Empty> : !filtered.length ?
      <Empty Icon={MagnifyingGlassIcon} title="Nenhum host encontrado" detail="Tente outro termo ou status.">
        <button className="button subtle" onClick={() => { setQuery(''); setFilter(''); }}>Limpar filtros</button>
      </Empty> :
      <div className="table-scroll"><table><thead><tr><th>Host</th><th>Ping ICMP</th><th>Porta TCP</th><th>Latência</th><th>Perda</th><th>Verificação</th>{showActions && <th><span className="sr-only">Ações</span></th>}</tr></thead>
        <tbody>{filtered.map((host) => <tr key={host.id}>
          <td><button className="host-link" onClick={() => onSelect(host.id)}><span className="host-icon"><DesktopTowerIcon size={18} /></span>
            <span><strong>{host.name}</strong><small>{host.address}</small></span></button></td>
          <td><span title={host.detail || undefined}><Badge state={host.icmp} /></span></td>
          <td>{host.port == null ? <span className="muted-text">—</span> : <div className="tcp-cell"><span className="port">{host.port}</span><Badge state={host.tcp} /></div>}</td>
          <td>{valueWithUnit(host.latency_ms, ' ms')}</td><td>{valueWithUnit(host.loss_pct, '%')}</td>
          <td>{active.includes(host.id) ? 'Em verificação' : displayTime(host.checked_at)}</td>
          {showActions && <td><div className="row-actions">
            <button className="icon-button" onClick={() => onCheck(host)} disabled={checking || active.includes(host.id)} aria-label={'Verificar ' + host.name} title="Verificar agora"><ArrowsClockwiseIcon size={17} /></button>
            <button className="icon-button" onClick={() => onRename(host)} aria-label={'Renomear ' + host.name} title="Renomear"><PencilSimpleIcon size={17} /></button>
            <button className="icon-button danger" onClick={() => onRemove(host)} aria-label={'Remover ' + host.name} title="Remover"><TrashIcon size={17} /></button>
          </div></td>}
        </tr>)}</tbody></table></div>}
  </section>;
}

const eventLabels = {
  new: 'Novo aparelho',
  ip_changed: 'IP alterado',
  not_seen: 'Não visto na busca',
  returned: 'Voltou a aparecer',
};

function InventoryReport({ data, onMonitor, onRename, onRecognize, recognizing, scanning }) {
  const [view, setView] = useState('inventory');
  const [query, setQuery] = useState('');
  const [classification, setClassification] = useState('all');
  const term = searchKey(query.trim());
  const devices = data.devices.filter((device) =>
    (classification === 'all' || device.recognized === (classification === 'recognized')) &&
    [device.alias, device.hostname, device.vendor, device.mac, ...device.addresses].some((value) => searchKey(value).includes(term))
  );
  const present = data.devices.filter((device) => device.present).length;
  const unknown = data.devices.filter((device) => !device.recognized).length;
  return <>
    <div className="table-tools">
      <div className="segmented" role="group" aria-label="Visualização da descoberta">
        <button aria-pressed={view === 'inventory'} onClick={() => setView('inventory')}>Inventário</button>
        <button aria-pressed={view === 'events'} onClick={() => setView('events')}>Linha do tempo</button>
      </div>
      <span className="result-count">{present} visto(s) · {unknown} desconhecido(s) no inventário</span>
    </div>
    {view === 'inventory' ? <>
      {data.devices.length > 0 && <div className="table-tools">
        <SearchField label="Buscar por nome, organização, IP ou MAC" value={query} onChange={setQuery} />
        <select aria-label="Filtrar reconhecimento" value={classification} onChange={(event) => setClassification(event.target.value)}>
          <option value="all">Todos os aparelhos</option>
          <option value="recognized">Conhecidos</option>
          <option value="unknown">Desconhecidos</option>
        </select>
      </div>}
      {!devices.length ? <Empty Icon={WifiHighIcon} title={data.devices.length ? 'Nenhum resultado' : 'Nenhum aparelho descoberto'} /> :
        <div className="table-scroll"><table><thead><tr><th>Aparelho</th><th>IPv4</th><th>Reconhecimento</th><th>Última busca</th><th>Primeiro registro</th><th>Último registro</th><th>Ações</th></tr></thead>
          <tbody>{devices.map((device) => <tr key={device.id}>
            <td className="device-identity">
              <strong>{device.alias || device.hostname || 'Sem apelido'}</strong>
              {device.hostname && <small className="device-interface">
                {device.alias ? 'Nome via ' + device.hostname_source + ' · ' + device.hostname : 'Nome via ' + device.hostname_source}
              </small>}
              <small className="device-interface port">{device.mac}</small>
              {device.vendor && <small className="device-interface">Organização MAC · {device.vendor}</small>}
            </td>
            <td className="port">{device.addresses.map((address) => <span className="inventory-address" key={address}>{address}</span>)}</td>
            <td><button className={'badge recognition-button ' + (device.recognized ? 'good' : 'muted')}
              aria-pressed={device.recognized} aria-label={'Marcar como ' + (device.recognized ? 'desconhecido: ' : 'conhecido: ') + (device.alias || device.hostname || device.mac)}
              disabled={recognizing !== null} onClick={() => onRecognize(device)}>
              {device.recognized ? <CheckCircleIcon size={15} /> : <ShieldCheckIcon size={15} />}
              {device.recognized ? 'Conhecido' : 'Desconhecido'}
            </button></td>
            <td>{device.present ? <Badge state="resolved" /> : <span className="badge muted"><ClockIcon size={15} /> Não visto</span>}</td>
            <td>{dateTimeFormat.format(new Date(device.first_seen))}</td>
            <td>{dateTimeFormat.format(new Date(device.last_seen))}</td>
            <td><div className="row-actions">
              <button className="icon-button" aria-label={'Editar apelido de ' + (device.alias || device.mac)} title="Editar apelido" disabled={scanning} onClick={() => onRename(device)}><PencilSimpleIcon size={17} /></button>
              <button className="button subtle" disabled={!device.present} onClick={() => onMonitor({ name: device.alias || device.hostname, address: device.addresses[0] })}>Monitorar</button>
            </div></td>
          </tr>)}</tbody></table></div>}
    </> : !data.events.length ? <Empty Icon={ClockIcon} title="Sem mudanças registradas" /> :
      <ul className="inventory-events">
        {data.events.map((event) => <li key={event.id}>
          <span className="host-icon">{event.kind === 'new' ? <PlusIcon size={17} /> :
            event.kind === 'not_seen' ? <MinusCircleIcon size={17} /> : <ArrowsClockwiseIcon size={17} />}</span>
          <div><strong>{eventLabels[event.kind]}</strong>
            <p>{event.alias || event.mac}{event.before_addresses.length > 0 && ' · ' + event.before_addresses.join(', ')}
              {event.after_addresses.length > 0 && (event.before_addresses.length ? ' → ' : ' · ') + event.after_addresses.join(', ')}</p>
          </div>
          <time dateTime={event.occurred_at}>{dateTimeFormat.format(new Date(event.occurred_at))}</time>
        </li>)}
      </ul>}
  </>;
}

function NotificationSettings() {
  const state = useApi('/settings/notifications', 5000);
  const [working, setWorking] = useState(false);
  const [feedback, setFeedback] = useState('');
  async function change(test = false) {
    setWorking(true);
    setFeedback('');
    try {
      if (test) {
        await api('/settings/notifications/test', { method: 'POST' });
        setFeedback('Notificação de teste enviada ao Windows.');
        state.reload();
      } else {
        const updated = await api('/settings/notifications', {
          method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ enabled: !state.data.enabled }),
        });
        state.replace(updated);
      }
    } catch (error) {
      setFeedback(error.message);
    } finally {
      setWorking(false);
    }
  }

  return <section className="panel settings-panel">
    <div className="settings-row">
      <span className="host-icon"><BellIcon size={19} /></span>
      <div className="settings-copy"><h2>Notificações do Windows</h2><p>Novos aparelhos e ocorrências TCP enquanto o servidor do NetPulse estiver ativo.</p></div>
      <div className="settings-actions">
        <button className="button subtle" disabled={!state.data?.supported || working} onClick={() => change(true)}>Enviar teste</button>
        <button className={'button ' + (state.data?.enabled ? 'primary' : '')}
          aria-pressed={state.data?.enabled || false} disabled={!state.data?.supported || working} onClick={() => change()}>
          {state.data?.enabled ? 'Ativadas' : 'Ativar'}
        </button>
      </div>
    </div>
    {state.data?.supported === false && <p className="settings-note">Recurso disponível no Windows com a biblioteca Windows-Toasts instalada.</p>}
    {(feedback || state.error || state.data?.last_error) && <p className="settings-note" role="status">{feedback || state.error || state.data.last_error}</p>}
  </section>;
}

function Devices({ onMonitor, onRename }) {
  const sources = useApi('/discovery/sources');
  const [source, setSource] = useState('');
  const [query, setQuery] = useState('');
  const [networkId, setNetworkId] = useState('');
  const [scanError, setScanError] = useState('');
  const [scanning, setScanning] = useState(false);
  const [recognizing, setRecognizing] = useState(null);
  const [updatingSchedule, setUpdatingSchedule] = useState(false);
  const selected = source || sources.data?.[0]?.id;
  const local = selected === 'local';
  const networks = useApi(local ? '/discovery/local/networks' : null);
  const link = networks.data?.find((item) => item.id === networkId) || networks.data?.[0];
  const inventory = useApi(local && link ? '/discovery/local/networks/' + encodeURIComponent(link.id) + '/inventory' : null);
  const schedules = useApi(local ? '/discovery/local/schedules' : null, 4000);
  const schedule = inventory.data?.scan_schedule;
  const otherSchedules = (schedules.data || []).filter((item) => item.network !== link?.inventory_key);
  const scanRunning = scanning || schedule?.scanning;
  const remote = useApi(selected && !local ? '/discovery/' + selected : null, 60000);
  const result = local
    ? { data: inventory.data, error: networks.error || inventory.error || scanError }
    : remote;
  const openwrt = selected === 'openwrt';
  const devices = result.data?.devices || [];
  const term = searchKey(query.trim());
  const filtered = devices.filter((device) =>
    [device.name, device.address, device.mac, device.interface].some((value) => searchKey(value).includes(term))
  );

  useEffect(() => {
    if (!local || !link?.inventory_key || !inventory.data || scanning || updatingSchedule || recognizing !== null) return;
    let active = true;
    let timer;
    const refresh = async () => {
      try {
        const updated = await api('/discovery/local/inventory?key=' + encodeURIComponent(link.inventory_key));
        if (active) inventory.replace(updated);
      } catch {
        if (active) timer = setTimeout(refresh, 3000);
      }
    };
    timer = setTimeout(refresh, 2000);
    return () => { active = false; clearTimeout(timer); };
  }, [local, link?.inventory_key, inventory.data, scanning, updatingSchedule, recognizing]);

  async function configure(enabled, minutes) {
    setUpdatingSchedule(true);
    setScanError('');
    try {
      const updated = await api('/discovery/local/schedules/' + encodeURIComponent(link.id), {
        method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ enabled, minutes }),
      });
      inventory.replace((previous) => ({ ...previous, scan_schedule: updated }));
      schedules.reload();
    } catch (error) {
      setScanError(error.message);
    } finally {
      setUpdatingSchedule(false);
    }
  }

  async function pauseOther(key) {
    setUpdatingSchedule(true);
    setScanError('');
    try {
      await api('/discovery/local/schedules/pause?key=' + encodeURIComponent(key), { method: 'POST' });
      schedules.reload();
    } catch (error) {
      setScanError(error.message);
    } finally {
      setUpdatingSchedule(false);
    }
  }

  async function recognize(device) {
    setRecognizing(device.id);
    setScanError('');
    try {
      await api('/discovery/local/devices/' + device.id + '/recognition', {
        method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ recognized: !device.recognized }),
      });
      inventory.replace((previous) => ({ ...previous,
        devices: previous.devices.map((item) => item.id === device.id ? { ...item, recognized: !device.recognized } : item),
      }));
    } catch (error) {
      setScanError(error.message);
    } finally {
      setRecognizing(null);
    }
  }

  async function discoverLocal() {
    const id = link.id;
    setScanning(true);
    setScanError('');
    try {
      const data = await api('/discovery/local/networks/' + encodeURIComponent(id) + '/scan', { method: 'POST' });
      inventory.replace(data.inventory);
    } catch (error) {
      setScanError(error.message);
    } finally {
      setScanning(false);
    }
  }

  return <section className="panel table-panel">
    <div className="section-head device-head">
      <div><h2>Dispositivos da rede</h2><p>{(local ? result.data?.last_scan : result.data?.updated_at)
        ? 'Última busca · ' + dateTimeFormat.format(new Date(local ? result.data.last_scan : result.data.updated_at))
        : 'Fontes de dispositivos disponíveis neste computador'}</p></div>
      {selected && <div className="device-controls">
        <select aria-label="Fonte de dispositivos" value={selected} disabled={scanning} onChange={(event) => { setSource(event.target.value); setQuery(''); setScanError(''); }}>
          {sources.data.map((option) => <option key={option.id} value={option.id}>{option.label}</option>)}
        </select>
        {!local && <button className="button" onClick={remote.reload}><ArrowsClockwiseIcon size={16} /> Atualizar lista</button>}
      </div>}
    </div>
    {selected && <p className="source-note">{local ?
      'O Windows procura endereços MAC na rede local por ARP. O resultado pode incluir registros em cache e aparelhos sem resposta ao ping.' : openwrt ?
      'Clientes Wi-Fi associados e concessões DHCP do OpenWrt. Uma concessão indica que o roteador atribuiu um IP ao dispositivo.' :
      'Entradas conhecidas pelo Windows. A lista pode omitir dispositivos e incluir entradas antigas.'}</p>}
    {local && <div className="table-tools">
      <select aria-label="Interface de rede" value={link?.id || ''} disabled={scanning || !networks.data?.length}
        onChange={(event) => { setNetworkId(event.target.value); setQuery(''); setScanError(''); }}>
        {!networks.data?.length && <option value="">{networks.data ? 'Nenhuma interface disponível' : 'Carregando interfaces…'}</option>}
        {networks.data?.map((item) => <option key={item.id} value={item.id}>{item.interface} · {item.subnet}</option>)}
      </select>
      <button className="button primary" onClick={discoverLocal} disabled={!link || scanRunning || schedule?.busy}>
        <MagnifyingGlassIcon size={17} /> {scanRunning ? 'Descobrindo…' : 'Descobrir dispositivos'}
      </button>
      <button className="button subtle" onClick={networks.reload} disabled={scanning}>Atualizar interfaces</button>
      <span className="result-count" role="status">{scanRunning ? 'Consultando endereços na rede local.' :
        inventory.data?.identity_pending ? 'Buscando nomes dos aparelhos…' : ''}</span>
    </div>}
    {local && schedule && <div className="settings-row schedule-row">
      <span className="host-icon"><ClockIcon size={19} /></span>
      <div className="settings-copy"><h3>Descoberta automática</h3><p>
        {schedule.enabled ? scanRunning ? 'Busca em andamento' :
          'Próxima busca · ' + dateTimeFormat.format(new Date(schedule.next_run)) : 'Pausada nesta rede'}
      </p>{schedule.last_error && <p role="status">{schedule.last_error}</p>}</div>
      <div className="settings-actions">
        <select aria-label="Intervalo da descoberta automática" value={schedule.minutes} disabled={updatingSchedule}
          onChange={(event) => configure(schedule.enabled, Number(event.target.value))}>
          {[...new Set([1, 5, 10, 15, 30, 60, schedule.minutes])].sort((a, b) => a - b).map((minutes) =>
            <option key={minutes} value={minutes}>A cada {minutes} min</option>)}
        </select>
        <button className={'button ' + (schedule.enabled ? 'subtle' : '')} disabled={updatingSchedule}
          aria-pressed={schedule.enabled} onClick={() => configure(!schedule.enabled, schedule.minutes)}>
          {schedule.enabled ? 'Pausar' : 'Ativar'}
        </button>
      </div>
    </div>}
    {local && otherSchedules.length > 0 && <div className="table-tools">
      <span className="settings-note">Outras redes agendadas</span>
      {otherSchedules.map((item) => <button className="button subtle" key={item.network} disabled={updatingSchedule}
        onClick={() => pauseOther(item.network)}>Pausar {item.network}</button>)}
    </div>}
    {local && link?.partial && <p className="source-note">Rede {link.local_subnet}. Esta busca cobre somente o bloco {link.subnet} que contém o IP deste computador.</p>}
    {local && inventory.data?.vendor_registry_available === false &&
      <p className="source-note">A base local do IEEE ainda não foi carregada. Os nomes via DNS continuam disponíveis.</p>}
    {(sources.error || result.error) && <p className="warning" role="alert">{sources.error || result.error}</p>}
    {!local && !!devices.length && <div className="table-tools">
      <SearchField label="Buscar por nome, IP ou MAC" value={query} onChange={setQuery} />
      <span className="result-count">{filtered.length} de {devices.length} dispositivos</span>
    </div>}
    {!sources.data && !sources.error ? <Empty Icon={CircleDashedIcon} title="Carregando fontes" /> :
      !selected ? <Empty Icon={WifiHighIcon} title="Nenhuma fonte disponível" detail="Configure a integração OpenWrt ou execute o NetPulse no Windows." /> :
      local ? result.data?.last_scan ?
        <InventoryReport key={link.id} data={result.data} onMonitor={onMonitor} scanning={scanRunning} onRecognize={recognize}
          recognizing={recognizing} onRename={(device) => onRename(device, (alias) => {
          inventory.replace((previous) => ({ ...previous, devices: previous.devices.map((item) => item.id === device.id ? { ...item, alias } : item),
            events: previous.events.map((event) => event.mac === device.mac ? { ...event, alias } : event) }));
        })} /> :
        <Empty Icon={scanning ? CircleDashedIcon : WifiHighIcon}
          title={scanRunning ? 'Descobrindo dispositivos' : link ? 'Pronto para descobrir' : 'Nenhuma interface selecionável'}
          detail={scanRunning ? 'A busca pode levar alguns segundos.' : link ? 'Selecione uma interface e inicie a busca.' : 'Conecte o computador a uma rede IPv4 privada para usar esta fonte.'} /> :
      !result.data && !result.error ? <Empty Icon={CircleDashedIcon} title="Consultando dispositivos" /> :
      !devices.length ? <Empty Icon={WifiHighIcon} title={result.error ? 'Lista indisponível' : 'Nenhum dispositivo na fonte'} /> :
      !filtered.length ? <Empty Icon={MagnifyingGlassIcon} title="Nenhum dispositivo encontrado" detail="Tente buscar por outro termo." /> :
      <div className="table-scroll"><table><thead><tr><th>Dispositivo</th><th>Endereço IP</th><th>Endereço MAC</th><th>Status da fonte</th><th>Ação</th></tr></thead>
        <tbody>{filtered.map((device) => <tr key={[device.mac, device.address, device.interface].join('/')}>
          <td><strong>{device.name || 'Sem nome'}</strong>{device.interface && <small className="device-interface">{device.interface}</small>}</td>
          <td>{device.address || '—'}</td><td className="port">{device.mac}</td><td><Badge state={device.state} /></td>
          <td>{device.address ? <button className="button subtle" onClick={() => onMonitor(device)}>Monitorar</button> : <span className="muted-text">IP indisponível</span>}</td>
        </tr>)}</tbody></table></div>}
  </section>;
}

function Dialog({ modal, close, save, rename, aliasDevice, remove }) {
  const ref = useRef(null);
  const returnFocus = useRef(document.activeElement);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    const dialog = ref.current;
    dialog.showModal();
    return () => {
      dialog.close();
      returnFocus.current?.focus();
    };
  }, []);
  const removing = modal.kind === 'remove';
  const renaming = modal.kind === 'rename';
  const editingAlias = modal.kind === 'alias';
  const title = editingAlias ? 'Editar apelido' : removing ? 'Remover host' : renaming ? 'Renomear host' : 'Adicionar host';

  async function submit(event) {
    event.preventDefault();
    const data = new FormData(event.currentTarget);
    setBusy(true);
    setError('');
    try {
      if (removing) await remove(modal.host);
      else if (renaming) await rename(modal.host.id, data.get('name'));
      else if (editingAlias) await aliasDevice(modal, data.get('alias'));
      else await save({ name: data.get('name'), address: data.get('address'), port: data.get('port') ? Number(data.get('port')) : null });
      close();
    } catch (failure) {
      setError(failure.message);
      setBusy(false);
    }
  }

  return <dialog ref={ref} onCancel={(event) => { event.preventDefault(); if (!busy) close(); }} className="dialog" aria-labelledby="dialog-title">
    <form onSubmit={submit}>
      <div className="section-head"><h2 id="dialog-title">{title}</h2>
        <button className="icon-button" type="button" aria-label="Fechar" disabled={busy} onClick={close}><XIcon size={20} /></button></div>
      {removing ? <p>Remover <strong>{modal.host.name}</strong> também apaga o histórico de medições desse host.</p> :
        editingAlias ? <div className="form-fields">
          <label>Apelido<input name="alias" autoFocus maxLength={64} defaultValue={modal.device.alias || ''} placeholder="Ex. TV da sala" /></label>
        </div> :
        <div className="form-fields">
          <label>Nome<input name="name" required autoFocus maxLength={64} defaultValue={renaming ? modal.host.name : modal.name} placeholder="Ex. Roteador" /></label>
          {!renaming && <>
            <label>IP ou domínio<input name="address" required maxLength={254} defaultValue={modal.address} placeholder="Ex. 192.168.1.1" autoCapitalize="none" /></label>
            <label>Porta TCP <span>(opcional)</span><input name="port" type="number" min="1" max="65535" placeholder="Ex. 443" /></label>
          </>}
        </div>}
      {error && <p className="warning" role="alert">{error}</p>}
      <div className="dialog-actions"><button className="button" type="button" onClick={close} disabled={busy}>Cancelar</button>
        <button className={'button ' + (removing ? 'destructive' : 'primary')} type="submit" disabled={busy}>
          {busy ? 'Aguarde…' : editingAlias ? 'Salvar apelido' : renaming ? 'Salvar nome' : title}</button></div>
    </form>
  </dialog>;
}

function App() {
  const [page, setPage] = useState(currentPage);
  const [theme, setTheme] = useState(document.documentElement.dataset.theme || 'dark');
  const [modal, setModal] = useState(null);
  const [hostId, selectHost] = useState(null);
  const [hours, setHours] = useState(1);
  const [feedback, setFeedback] = useState(null);
  const [checking, setChecking] = useState(false);
  const list = useApi('/hosts', 2500);
  const hosts = list.data?.hosts || [];
  const active = list.data?.active || [];
  const selectedHost = hosts.find((host) => host.id === hostId) || hosts[0];
  const history = useApi(page === 'overview' && selectedHost ? '/hosts/' + selectedHost.id + '/history?hours=' + hours : null, 5000);
  const alerts = useApi(page === 'overview' || page === 'alerts' ? '/alerts' : null, 2500);
  const openAlerts = alerts.data?.alerts.filter((alert) => !alert.recovered_at).length;

  useEffect(() => {
    const syncPage = () => { setPage(currentPage()); setFeedback(null); };
    addEventListener('hashchange', syncPage);
    return () => removeEventListener('hashchange', syncPage);
  }, []);
  useEffect(() => {
    document.documentElement.dataset.theme = theme;
    try { localStorage.setItem('netpulse-theme', theme); } catch {}
  }, [theme]);

  const measured = hosts.filter((host) => host.loss_pct != null);
  const latencies = measured.filter((host) => host.latency_ms != null);
  const lastCheck = hosts.reduce((last, host) => host.checked_at > last ? host.checked_at : last, '');
  const average = (rows, key) => rows.length ? rows.reduce((sum, row) => sum + row[key], 0) / rows.length : null;
  const responding = measured.filter((host) => host.icmp !== 'offline').length;
  const openAdd = () => setModal({ kind: 'add' });
  const openLocal = () => setModal({ kind: 'add', name: 'Computador local', address: '127.0.0.1' });
  const openDevice = (device) => setModal({ kind: 'add', name: device.name || device.address, address: device.address });
  const viewHost = (id) => { selectHost(id); location.hash = 'visao-geral'; window.scrollTo({ top: 0 }); };

  async function saveHost(host) {
    const added = await api('/hosts', { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(host) });
    selectHost(added.id);
    list.reload();
    setFeedback({ message: 'Host adicionado. A primeira verificação foi agendada.' });
  }
  async function removeHost(host) {
    await api('/hosts/' + host.id, { method: 'DELETE' });
    list.reload();
    setFeedback({ message: 'Host removido.' });
  }
  async function renameHost(id, name) {
    await api('/hosts/' + id, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ name }) });
    list.reload();
    setFeedback({ message: 'Nome do host atualizado.' });
  }
  async function saveAlias({ device, callback }, value) {
    const alias = value.trim();
    await api('/discovery/local/devices/' + device.id, { method: 'PATCH', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify({ alias }) });
    callback(alias || null);
    setFeedback({ message: alias ? 'Apelido atualizado.' : 'Apelido removido.' });
  }
  async function checkNow(host) {
    setChecking(true);
    try {
      const { queued } = await api(host ? '/hosts/' + host.id + '/checks' : '/checks', { method: 'POST' });
      list.reload();
      const message = queued
        ? host ? 'Verificação iniciada para ' + host.name + '.' : 'Verificação iniciada.'
        : host ? 'Este host já está em verificação.' : 'Os hosts já estão em verificação.';
      setFeedback({ message });
    } catch (error) {
      setFeedback({ message: error.message, error: true });
    } finally {
      setChecking(false);
    }
  }

  const heading = {
    overview: ['Visão geral da rede', 'Acompanhe a latência, a perda de pacotes e a disponibilidade dos seus hosts.'],
    hosts: ['Hosts', 'Gerencie os endereços e serviços que o NetPulse acompanha.'],
    devices: ['Dispositivos', 'Consulte os dispositivos conhecidos na sua rede e escolha quais monitorar.'],
    alerts: ['Alertas', 'Acompanhe as quedas e recuperações de serviços TCP.'],
  }[page];

  return <div className="app">
    <aside className="sidebar">
      <a className="brand" href="#visao-geral"><span className="brand-mark"><PulseIcon size={24} weight="bold" /></span><span>NetPulse<small>Monitoramento local</small></span></a>
      <nav aria-label="Navegação principal">
        {nav.map(({ id, hash, Icon, label }) => <a href={'#' + hash} key={id} aria-current={page === id ? 'page' : undefined}><Icon size={19} weight={page === id ? 'fill' : 'regular'} />{label}</a>)}
      </nav>
      <div className="sidebar-footer">
        <div className="environment"><GlobeHemisphereWestIcon size={20} /><div><strong>Instância local</strong><small>127.0.0.1</small></div></div>
      </div>
    </aside>
    <div className="workspace">
      <header className="topbar">
        <div className="breadcrumb"><span>Monitoramento</span><span aria-hidden="true">/</span><strong>{nav.find(({ id }) => id === page).label}</strong></div>
        <div className="topbar-actions">
          <span className={'connection ' + (list.error ? 'connection-error' : '')}>
            {list.error ? <WarningCircleIcon size={15} /> : <i aria-hidden="true" />}
            {list.error ? 'API indisponível' : list.data ? 'Monitor ativo' : 'Conectando'}
          </span>
          <div className="theme-control" role="group" aria-label="Tema do painel">
            <button className="icon-button" aria-label="Tema claro" aria-pressed={theme === 'light'} onClick={() => setTheme('light')}><SunIcon size={18} /></button>
            <button className="icon-button" aria-label="Tema escuro" aria-pressed={theme === 'dark'} onClick={() => setTheme('dark')}><MoonIcon size={18} /></button>
          </div>
        </div>
      </header>
      <main>
        <div className="page-heading"><div><h1>{heading[0]}</h1><p>{heading[1]}</p>
          {page === 'overview' && lastCheck && <span className="last-check"><ClockIcon size={15} /> Última medição às {displayTime(lastCheck)}</span>}
        </div>
          <div className="page-actions">
            {(page === 'overview' || page === 'hosts') && <button className="button" onClick={() => checkNow()} disabled={!hosts.length || checking || active.length === hosts.length}><ArrowsClockwiseIcon size={17} /> Verificar agora</button>}
            <button className="button primary" onClick={openAdd}><PlusIcon size={18} weight="bold" /> Adicionar host</button>
          </div>
        </div>
        {list.error && <p className="warning" role="alert">Falha ao consultar o monitor. {list.error}</p>}
        <div role="status">{feedback && <p className={feedback.error ? 'warning' : 'feedback'}>{feedback.message}</p>}</div>
        {page === 'overview' && <>
          {openAlerts > 0 && <a className="panel open-alert-banner" href="#alertas">
            <WarningCircleIcon size={19} /><strong>{openAlerts} {openAlerts === 1 ? 'alerta TCP em aberto' : 'alertas TCP em aberto'}</strong><span>Ver alertas</span>
          </a>}
          <div className="metrics">
            <Metric Icon={DesktopTowerIcon} title="Hosts monitorados" value={list.data ? hosts.length : '—'} note={'Rodadas a cada ' + (list.data?.interval || 60) + ' s'} accent />
            <Metric Icon={ActivityIcon} title="Hosts respondendo" value={list.data ? responding : '—'} note={measured.length + ' com medição ICMP'} />
            <Metric Icon={GaugeIcon} title="Latência média" value={valueWithUnit(average(latencies, 'latency_ms'), '')} unit="ms" note="Última leitura dos hosts com resposta" />
            <Metric Icon={ClockIcon} title="Perda média" value={valueWithUnit(average(measured, 'loss_pct'), '')} unit="%" note="Última leitura ICMP dos hosts medidos" />
          </div>
          <div className="performance"><History hosts={hosts} selected={selectedHost?.id} setSelected={selectHost} history={history} hours={hours} setHours={setHours} />
            <Availability activeHost={selectedHost} history={history} /></div>
        </>}
        {(page === 'alerts' || page === 'devices') && <NotificationSettings />}
        {page === 'alerts' ? <Alerts state={alerts} onSelect={viewHost} /> :
          page === 'devices' ? <Devices onMonitor={openDevice} onRename={(device, callback) => setModal({ kind: 'alias', device, callback })} /> :
          <HostTable key={page} hosts={hosts} active={active} showActions={page === 'hosts'} onSelect={viewHost}
            onAdd={openAdd} onLocal={openLocal} onCheck={checkNow} checking={checking}
            onRename={(host) => setModal({ kind: 'rename', host })} onRemove={(host) => setModal({ kind: 'remove', host })}
            loading={!list.data && !list.error} />}
      </main>
    </div>
    {modal && <Dialog modal={modal} close={() => setModal(null)} save={saveHost} rename={renameHost} aliasDevice={saveAlias} remove={removeHost} />}
  </div>;
}

createRoot(document.getElementById('root')).render(<App />);

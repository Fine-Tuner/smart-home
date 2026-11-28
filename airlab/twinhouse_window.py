"""Window experiment (User-3) and grey-box vs neural-network comparison.

Experiment 1: learn the Child1 window effect on room temperatures from the first
half of User-3 and test on the second half (W0 none, W1 constant, W2 weather-driven,
W2+D with per-room unknown-heat states in the Kalman filter, NARX NN).
Experiment 2: the same NN on the PRBS -> free-float day-ahead task.
Rules: docs/twinhouse-window-protocol.md (written before fitting).
"""
from __future__ import annotations

from datetime import datetime
import hashlib
import json
from pathlib import Path

import numpy as np
from scipy.linalg import expm
from scipy.optimize import least_squares

from . import twinhouse_thermal as th
from .cfd import ROOT
from .twinhouse_rom import update
from scripts.prepare_twinhouse_data import CET, timestamp

TRAIN = (datetime(2019, 3, 22, 10, 30), datetime(2019, 4, 8, 10, 30))
TEST = (datetime(2019, 4, 8, 10, 30), datetime(2019, 4, 25, 10, 30))
C1 = th.ROOM_NAMES.index('child1')
TOUT = th.INPUTS.index('AmbientAirTemperature')
WINDOW_PARAMS = dict(W0=[], W1=['win_k'], W2=['win_a', 'win_b', 'win_c'])
WIN_BOUNDS = dict(win_k=(.1, 2000.), win_a=(1e-3, 1e5), win_b=(1e-3, 1e5), win_c=(1e-3, 1e5))
WIN_START = dict(win_k=50., win_a=73., win_b=306., win_c=729.)
DISTURBANCE = dict(process_W=10., initial_W=50.)
HORIZON_OPEN = 36  # 6 h
MAX_NFEV = 400  # raised from 200 for every variant after the first run stopped at the cap
NN = dict(hidden=32, learning_rate=.003, epochs=4000, l2=1e-4, validation_fraction=.2, seed=0)


# ---------------------------------------------------------------- grey-box with a window term
class WindowThermal(th.Thermal):
    def __init__(self, p, airflow, variant):
        super().__init__(p, airflow, True)
        self.variant = variant

    def q_window(self, opening, wind, dT):
        """Standard m3/h exchange between Child1 and outdoor air (not rounded: it must stay differentiable)."""
        if self.variant == 'W0' or opening <= 0: return 0.
        q = self.p['win_k'] if self.variant == 'W1' else \
            np.sqrt(self.p['win_a']*wind**2+self.p['win_b']*max(dT, 0.)+self.p['win_c'])
        return float(opening*q)

    def matrices(self, key):
        A, B = self.continuous(np.array(key[3:]), key[0], key[1])
        g = th.RHO_C*key[2]; A[C1, C1] -= g/self.Ca[C1]; B[C1, TOUT] += g/self.Ca[C1]
        D = np.zeros((20, 10)); D[np.arange(10), np.arange(10)] = 1/self.Ca  # unknown heat (W) to air nodes
        return A, B, D

    def discrete(self, key):  # key = (door, attic, q_window, *flows); cached only for closed-window steps
        if key not in self.cache:
            A, B, D = self.matrices(key)
            nb = B.shape[1]; Bx = np.hstack([B, D]); n = 20+Bx.shape[1]
            M = np.zeros((n, n)); M[:20, :20] = A; M[:20, 20:] = Bx
            E = expm(M*th.DT_H)
            self.cache[key] = (E[:20, :20], E[:20, 20:20+nb], E[:20, 20+nb:])
        return self.cache[key]

    def exact(self, key, u):
        """Exact zero-order-hold step for an open window: forced response for this step's inputs only."""
        A, B, D = self.matrices(key)
        M = np.zeros((31, 31)); M[:20, :20] = A; M[:20, 20:30] = D; M[:20, 30] = B@u
        E = expm(M*th.DT_H)
        return E[:20, :20], E[:20, 30], E[:20, 20:30]

    @staticmethod
    def prepared(b):
        mid = lambda x: (x[:-1]+x[1:])/2
        return dict(flows=np.round(mid(b['flows'])/5)*5, door=mid(b['kitchen_door']), attic=mid(b['attic']),
                    window=mid(b['window']), wind=mid(b['wind']), u=mid(b['inputs']))

    def step(self, pr, k, x):
        """Returns (Phi, forced response for this step's known inputs, unknown-heat input matrix)."""
        q = self.q_window(pr['window'][k], pr['wind'][k], x[C1]-pr['u'][k, TOUT]); u = pr['u'][k]
        key = (float(pr['door'][k]), float(pr['attic'][k]), q, *map(float, pr['flows'][k]))
        if q > 0: return self.exact(key, u)
        Phi, Gam, Gd = self.discrete(key)
        return Phi, Gam@u, Gd

    def simulate(self, b, x0, unknown_heat=None):
        pr = self.prepared(b); x = np.asarray(x0, float).copy(); d = np.zeros(10) if unknown_heat is None else unknown_heat
        out = [x[:10].copy()]
        for k in range(len(pr['u'])):
            Phi, forced, Gd = self.step(pr, k, x)
            x = Phi@x+forced+Gd@d; out.append(x[:10].copy())
        return np.array(out)

    def filter(self, b, measured, unknown=False, settings=th.KALMAN):
        """Causal Kalman filter. With unknown=True, ten random-walk unknown-heat states (W) are added."""
        pr = self.prepared(b); n = 30 if unknown else 20
        z = np.concatenate([measured[0], measured[0], np.zeros(n-20)])
        P = np.diag([settings['initial_air_std_K']**2]*10+[settings['initial_mass_std_K']**2]*10+[DISTURBANCE['initial_W']**2]*(n-20))
        Q = np.diag([settings['process_air_std_K']**2]*10+[settings['process_mass_std_K']**2]*10+[DISTURBANCE['process_W']**2]*(n-20))
        H = np.zeros((10, n)); H[:, :10] = np.eye(10); R = settings['sensor_std_K']**2
        out = [z.copy()]
        for k in range(len(pr['u'])):
            Phi, forced, Gd = self.step(pr, k, z)
            F = np.eye(n); F[:20, :20] = Phi
            if unknown: F[:20, 20:] = Gd
            z = F@z; z[:20] += forced; P = F@P@F.T+Q
            z, P = update(z, P, H, measured[k+1], R); out.append(z.copy())
        out = np.array(out)
        return out[:, :20], (out[:, 20:] if unknown else np.zeros((len(out), 10)))


def window_bound(name):
    return WIN_BOUNDS[name] if name in WIN_BOUNDS else th.bound(name)


def fit_window(train, airflow, variant, start):
    if train['time'][-1] >= timestamp(TEST[0]): raise ValueError('Fit accepts the User-3 training half only')
    keys = th.names(True)+WINDOW_PARAMS[variant]; b = th.boundary(train); y = train['temperature']
    x0 = np.concatenate([y[0], y[0]])
    init = {k: float(np.clip(start[k] if k in start else WIN_START[k], *window_bound(k))) for k in keys}

    def residual(z):
        sim = WindowThermal(th.unpack(z, keys), airflow, variant).simulate(b, x0)
        return (sim[th.BURN_IN_STEPS:]-y[th.BURN_IN_STEPS:]).ravel()
    lower = th.pack({k: window_bound(k)[0] for k in keys}, keys); upper = th.pack({k: window_bound(k)[1] for k in keys}, keys)
    result = least_squares(residual, th.pack(init, keys), bounds=(lower, upper), x_scale='jac', max_nfev=MAX_NFEV)
    s = np.linalg.svd(result.jac, compute_uv=False)
    zero = [k for k, c in zip(keys, np.linalg.norm(result.jac, axis=0)) if c == 0]
    return th.unpack(result.x, keys), dict(success=bool(result.success), status=int(result.status), message=result.message,
                                          evaluations=int(result.nfev), train_rmse_K=float(np.sqrt(np.mean(result.fun**2))),
                                          jacobian_condition_number=float(s[0]/s[-1]) if s[-1] > 0 else None,
                                          zero_sensitivity_parameters=zero,
                                          near_bound=[k for k, z, lo, hi in zip(keys, result.x, lower, upper) if min(z-lo, hi-z) < .02])


# ---------------------------------------------------------------- NARX neural network (numpy)
def exogenous(b):
    """Per-interval inputs (endpoint averages): same information the grey-box receives."""
    mid = lambda x: (x[:-1]+x[1:])/2
    return np.column_stack([mid(b['inputs']), mid(b['kitchen_door']), mid(b['attic']), mid(b['window']), mid(b['wind'])])


def features(T, T_prev, exo):
    return np.concatenate([T, T-T_prev, exo], axis=-1)


class NARX:
    def __init__(self, settings=NN):
        self.s = settings

    def _forward(self, X, w):
        h = np.tanh(X@w['W1']+w['b1']); return h, h@w['W2']+w['b2']

    def loss_grad(self, X, Y, w):
        h, out = self._forward(X, w); g = 2*(out-Y)/Y.size; l2 = self.s['l2']
        loss = float(np.mean((out-Y)**2)+l2*(np.sum(w['W1']**2)+np.sum(w['W2']**2)))
        dz = (g@w['W2'].T)*(1-h**2)
        return loss, dict(W2=h.T@g+2*l2*w['W2'], b2=g.sum(0), W1=X.T@dz+2*l2*w['W1'], b1=dz.sum(0))

    def fit(self, X, Y):
        self.mx, self.sx = X.mean(0), X.std(0); self.sx[self.sx < 1e-9] = 1
        self.my, self.sy = Y.mean(0), Y.std(0); self.sy[self.sy < 1e-9] = 1
        Xs, Ys = (X-self.mx)/self.sx, (Y-self.my)/self.sy
        cut = int(len(X)*(1-self.s['validation_fraction']))
        rng = np.random.default_rng(self.s['seed']); h = self.s['hidden']
        w = dict(W1=rng.normal(0, 1/np.sqrt(X.shape[1]), (X.shape[1], h)), b1=np.zeros(h),
                 W2=rng.normal(0, 1/np.sqrt(h), (h, Y.shape[1])), b2=np.zeros(Y.shape[1]))
        m = {k: np.zeros_like(v) for k, v in w.items()}; v2 = {k: np.zeros_like(v) for k, v in w.items()}
        best = (np.inf, None, 0); history = []
        for t in range(1, self.s['epochs']+1):
            loss, g = self.loss_grad(Xs[:cut], Ys[:cut], w)
            for k in w:
                m[k] = .9*m[k]+.1*g[k]; v2[k] = .999*v2[k]+.001*g[k]**2
                w[k] = w[k]-self.s['learning_rate']*(m[k]/(1-.9**t))/(np.sqrt(v2[k]/(1-.999**t))+1e-8)
            val = float(np.mean((self._forward(Xs[cut:], w)[1]-Ys[cut:])**2))
            if val < best[0]: best = (val, {k: v.copy() for k, v in w.items()}, t)
            if t % 500 == 0: history.append(dict(epoch=t, train=loss, validation=val))
        self.w = best[1]
        self.info = dict(best_epoch=best[2], best_validation_mse_standardized=best[0], history=history,
                         train_samples=cut, validation_samples=len(X)-cut, parameters=sum(v.size for v in self.w.values()))
        return self

    def step(self, x):
        return self._forward((x-self.mx)/self.sx, self.w)[1]*self.sy+self.my

    def rollout(self, T_prev, T0, exo):
        out = []; prev, cur = T_prev.copy(), T0.copy()
        for e in exo:
            nxt = cur+self.step(features(cur, prev, e)[None])[0]; out.append(nxt); prev, cur = cur, nxt
        return np.array(out)


def nn_train(seg):
    b = th.boundary(seg); T = seg['temperature']; E = exogenous(b)
    X = features(T[1:-1], T[:-2], E[1:]); Y = T[2:]-T[1:-1]
    return NARX().fit(X, Y)


# ---------------------------------------------------------------- evaluation
def rmse(a, b, axis=None): return float(np.sqrt(np.mean((np.asarray(a)-np.asarray(b))**2, axis=axis)))


def starts(joined, n0):
    t = joined['time']; w = joined['window']; day, before, after = [], [], []
    for k in range(n0, len(t)):
        d = datetime.fromtimestamp(int(t[k]), CET)
        if (d.hour, d.minute) == (0, 0) and k+144 < len(t): day.append(k)
        if w[k] == 1 and w[k-1] == 0:
            if k-1 >= n0 and k-1+HORIZON_OPEN < len(t): before.append(k-1)
            if k+3+HORIZON_OPEN < len(t): after.append(k+3)
    return dict(day_ahead=(day, 144), before_opening=(before, HORIZON_OPEN), after_opening_30min=(after, HORIZON_OPEN))


def forecast_table(joined, n0, predict):
    """predict(k, H) -> (H,10) forecast from sample k using information up to k only."""
    T = joined['temperature']; table = {}
    for name, (ks, H) in starts(joined, n0).items():
        F = np.array([predict(k, H) for k in ks]); Y = np.array([T[k+1:k+H+1] for k in ks])
        P = np.array([np.repeat(T[k:k+1], H, 0) for k in ks])
        open_days = np.array([joined['window'][k+1:k+H+1].mean() > .5 for k in ks])
        entry = dict(count=len(ks), starts=[datetime.fromtimestamp(int(joined['time'][k]), CET).isoformat() for k in ks],
                     all_rooms_rmse_K=rmse(F, Y), child1_rmse_K=rmse(F[..., C1], Y[..., C1]),
                     persistence_all_rooms_rmse_K=rmse(P, Y), persistence_child1_rmse_K=rmse(P[..., C1], Y[..., C1]),
                     room_rmse_K=np.sqrt(np.mean((F-Y)**2, axis=(0, 1))).tolist())
        if name == 'day_ahead':
            for flag, label in [(True, 'window_open_days'), (False, 'window_closed_days')]:
                s = open_days == flag
                if s.any(): entry[label] = dict(count=int(s.sum()), all_rooms_rmse_K=rmse(F[s], Y[s]), child1_rmse_K=rmse(F[s][..., C1], Y[s][..., C1]),
                                                persistence_all_rooms_rmse_K=rmse(P[s], Y[s]), persistence_child1_rmse_K=rmse(P[s][..., C1], Y[s][..., C1]))
        table[name] = entry; table[name+'_forecasts'] = F
    return table


def greybox_predictor(model, joined, unknown):
    states, heat = model.filter(th.boundary(joined), joined['temperature'], unknown)
    return lambda k, H: model.simulate(th.boundary(th.window(joined, k, k+H+1)), states[k], heat[k] if unknown else None)[1:]


def nn_predictor(net, joined):
    E = exogenous(th.boundary(joined)); T = joined['temperature']
    return lambda k, H: net.rollout(T[k-1], T[k], E[k:k+H])


def strip(table): return {k: v for k, v in table.items() if not k.endswith('_forecasts')}


def build():
    data = th.load(); airflow = th.airflow_coefficients()
    train = th.segment(data, *TRAIN, allow_window=True); test = th.segment(data, *TEST, allow_window=True)
    warm = th.window(train, len(train['time'])-th.BURN_IN_STEPS-1, len(train['time']))
    joined = {k: np.concatenate([warm[k], test[k]]) for k in warm}; n0 = len(warm['time'])
    if not np.all(np.diff(joined['time']) == 600): raise ValueError('Warm-up and test are not contiguous')
    prbs_params = json.loads((ROOT/'artifacts/twinhouse-thermal.json').read_text())['variants']['coupled']['parameters']
    report = dict(protocol='docs/twinhouse-window-protocol.md', train=[x.isoformat() for x in TRAIN], test=[x.isoformat() for x in TEST],
                  rooms=th.ROOM_NAMES, nn_settings=NN, disturbance=DISTURBANCE, kalman=th.KALMAN,
                  window_openings_train=int(np.sum(np.diff(train['window']) > 0)), window_openings_test=int(np.sum(np.diff(test['window']) > 0)),
                  experiment1={}, physical_accuracy_validated=False)
    tables = {}
    for variant in ['W0', 'W1', 'W2']:
        p, info = fit_window(train, airflow, variant, prbs_params)
        model = WindowThermal(p, airflow, variant)
        report['experiment1'][variant] = dict(parameters=p, fit=info)
        tables[variant] = forecast_table(joined, n0, greybox_predictor(model, joined, False))
        report['experiment1'][variant]['evaluation'] = strip(tables[variant])
        if variant == 'W2':
            tables['W2+D'] = forecast_table(joined, n0, greybox_predictor(model, joined, True))
            report['experiment1']['W2+D'] = dict(parameters='same as W2', evaluation=strip(tables['W2+D']))
            q = [model.q_window(1, v, dT) for v, dT in [(0, 10), (2, 10), (2, 20), (5, 15)]]
            report['experiment1']['W2']['window_flow_examples_m3_h'] = dict(zip(['calm_dT10', 'wind2_dT10', 'wind2_dT20', 'wind5_dT15'], q))
        print(json.dumps({variant: dict(fit=info, day=tables[variant]['day_ahead']['all_rooms_rmse_K'],
                                        before=tables[variant]['before_opening']['child1_rmse_K'],
                                        after=tables[variant]['after_opening_30min']['child1_rmse_K'])}), flush=True)
    net = nn_train(train)
    tables['NN'] = forecast_table(joined, n0, nn_predictor(net, joined))
    report['experiment1']['NN'] = dict(training=net.info, evaluation=strip(tables['NN']))
    # Experiment 2: NN on the PRBS -> free-float day-ahead task of the thermal grey-box.
    prbs = th.segment(data, *th.TRAIN); free = th.segment(data, *th.TEST)
    warm2 = th.window(prbs, len(prbs['time'])-th.BURN_IN_STEPS-1, len(prbs['time']))
    joined2 = {k: np.concatenate([warm2[k], free[k]]) for k in warm2}; n2 = len(warm2['time'])
    net2 = nn_train(prbs); predict = nn_predictor(net2, joined2); T2 = joined2['temperature']
    ks = [k for k in range(n2, len(T2)-144) if datetime.fromtimestamp(int(joined2['time'][k]), CET).strftime('%H:%M') == '00:00']
    F = np.array([predict(k, 144) for k in ks]); Y = np.array([T2[k+1:k+145] for k in ks])
    gb = json.loads((ROOT/'artifacts/twinhouse-thermal.json').read_text())['variants']['coupled']['evaluation_b']
    report['experiment2'] = dict(nn_training=net2.info, forecasts=len(ks), nn_rmse_K=rmse(F, Y),
                                 nn_by_horizon={f'{h}h': rmse(F[:, 6*h-1], Y[:, 6*h-1]) for h in (1, 6, 12, 24)},
                                 nn_room_rmse_K=np.sqrt(np.mean((F-Y)**2, axis=(0, 1))).tolist(),
                                 greybox_rmse_K=gb['model']['rmse_K'], greybox_by_horizon={h: v['model'] for h, v in gb['by_horizon'].items()},
                                 persistence_rmse_K=gb['persistence']['rmse_K'], starts_match_greybox=[datetime.fromtimestamp(int(joined2['time'][k]), CET).isoformat() for k in ks] == gb['starts'])
    report['source_sha256'] = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
    report['data_cache_sha256'] = hashlib.sha256(th.CACHE.read_bytes()).hexdigest()
    out = ROOT/'artifacts'
    (out/'twinhouse-window.json').write_text(json.dumps(report, ensure_ascii=False, allow_nan=False, indent=2)+'\n')
    plot(report, tables, joined, n0, out/'twinhouse-window.png')
    return report


def plot(report, tables, joined, n0, path):
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    names = ['W0', 'W1', 'W2', 'W2+D', 'NN']; colors = dict(W0='#8a8a8a', W1='#bf834b', W2='#15947c', **{'W2+D': '#183f48'}, NN='#b0413e')
    fig, axes = plt.subplots(2, 3, figsize=(17, 9), layout='constrained')
    for ax, key, title in zip(axes[0], ['day_ahead', 'before_opening', 'after_opening_30min'],
                              ['Day-ahead (00:00, 24 h)', '10 min before window opens (6 h)', '30 min after opening (6 h)']):
        x = np.arange(len(names)); width = .38
        ax.bar(x-width/2, [tables[n][key]['all_rooms_rmse_K'] for n in names], width, color=[colors[n] for n in names], alpha=.55, label='All rooms')
        ax.bar(x+width/2, [tables[n][key]['child1_rmse_K'] for n in names], width, color=[colors[n] for n in names], label='Child1 (window room)')
        ax.axhline(tables['W0'][key]['persistence_child1_rmse_K'], color='k', ls=':', lw=1, label='Persistence, Child1')
        ax.set_xticks(x, names); ax.set_ylabel('RMSE (K)'); ax.set_title(title, fontsize=11); ax.grid(alpha=.2, axis='y')
    axes[0, 0].legend(fontsize=8, frameon=False)
    T = joined['temperature']; ks = tables['W0']['before_opening']['count']
    for ax, i in zip(axes[1], range(3)):
        k = int(np.searchsorted(joined['time'], timestamp(datetime.fromisoformat(tables['W0']['before_opening']['starts'][i]))))
        h = np.arange(HORIZON_OPEN+1)*10/60
        ax.plot(h, T[k:k+HORIZON_OPEN+1, C1], 'o-', ms=2, color='k', label='Measured Child1')
        for n in names:
            ax.plot(h[1:], tables[n]['before_opening_forecasts'][i][:, C1], color=colors[n], label=n)
        ax.set(title=f"Child1 from {tables['W0']['before_opening']['starts'][i][5:16]} (window opens at 10 min)", xlabel='Hours', ylabel='°C'); ax.grid(alpha=.2)
    axes[1, 0].legend(fontsize=8, frameon=False)
    fig.suptitle('Twin House User-3 | window effect learned from first half, tested on second half | grey-box variants vs NARX NN', fontsize=13)
    fig.savefig(path, dpi=120); plt.close(fig)


if __name__ == '__main__':
    build()

# GridSense forecasting: the exact training pipeline that produced models/forecast/champion (gru-d0f6d74b4d5f).
# COLAB ONLY. Each "# %%" block is one Colab cell. Run top to bottom on a GPU runtime (T4).
# Run the rolling-origin block (optional) before the final block if you want it included in report.json.
# Reproducibility: seed 42, data version = sha256 of the cleaned load matrix (printed in the report).

# %% Cell 1: setup
# !pip -q install mlflow
import os, json, random, hashlib, zipfile, glob
import numpy as np, pandas as pd, torch, torch.nn as nn
import matplotlib.pyplot as plt
from sklearn.linear_model import Ridge

SEED = 42
L, H = 168, 24                 # input window (hours), forecast horizon (hours)
MASK_OUTAGES = True            # exclude outage hours from targets/inputs (see docs/decisions/0005)
def seed_all(s=SEED):
    random.seed(s); np.random.seed(s); torch.manual_seed(s); torch.cuda.manual_seed_all(s)
seed_all()
DEVICE = torch.device("cuda" if torch.cuda.is_available() else "cpu"); print("device:", DEVICE)

# %% Cell 2: upload and unzip
from google.colab import files
up = files.upload()                                   # choose gridsense_starter.zip
# !rm -rf /content/gs && mkdir -p /content/gs
with zipfile.ZipFile(list(up.keys())[0]) as z:
    z.extractall("/content/gs")
RAW = glob.glob("/content/gs/**/data/raw", recursive=True)[0]
print(RAW, os.listdir(RAW))

# %% Cell 3: load and clean (a throwaway version of the Platform pipeline; docs/decisions/0001, 0005)
FEEDERS_DF = pd.read_csv(f"{RAW}/feeders.csv").set_index("feeder_id")
FEEDERS = list(FEEDERS_DF.index); F = len(FEEDERS)
ZONES = sorted(FEEDERS_DF.zone.unique()); ZI = np.array([ZONES.index(z) for z in FEEDERS_DF.zone])
GRID = pd.date_range("2023-01-01 00:00", "2024-09-30 23:00", freq="h")   # IST wall-clock, naive
T = len(GRID)

def parse_ts_to_ist(s):
    """3 source conventions -> IST wall-clock. +05:30 as-is; 'Z' is true UTC (+5:30); dd/mm/yyyy assumed IST."""
    s = s.astype(str).str.strip()
    out = pd.Series(pd.NaT, index=s.index, dtype="datetime64[ns]")
    m_off, m_z, m_sl = s.str.endswith("+05:30"), s.str.endswith("Z"), s.str.contains("/", regex=False)
    out[m_off] = pd.to_datetime(s[m_off].str[:-6], format="%Y-%m-%dT%H:%M:%S")
    out[m_z]   = (pd.to_datetime(s[m_z], utc=True) + pd.Timedelta(hours=5, minutes=30)).dt.tz_localize(None)
    out[m_sl]  = pd.to_datetime(s[m_sl], format="%d/%m/%Y %H:%M")
    return out

def fill_short_gaps(s, maxlen=2):
    """Interpolate only NaN runs of <= maxlen hours; longer gaps stay NaN. Returns (series, estimated_mask)."""
    isna = s.isna()
    runid = (isna != isna.shift()).cumsum()
    runlen = isna.groupby(runid).transform("sum")
    interp = s.interpolate(limit_area="inside")
    m = isna & (runlen <= maxlen) & interp.notna()
    out = s.copy(); out[m] = interp[m]
    return out, m

# ---- feeder load
fl = pd.read_csv(f"{RAW}/feeder_load_raw.csv.gz")
fl["ts"] = parse_ts_to_ist(fl["timestamp"]); print("unparsed ts:", fl.ts.isna().sum())
fl["kw"] = np.where(fl["unit"].str.upper() == "MW", fl["load_kw"] * 1000, fl["load_kw"])   # MW -> kW
n0 = len(fl); fl = fl.drop_duplicates(["feeder_id", "ts"], keep="last"); print("duplicates removed:", n0 - len(fl))
ok = (fl.kw > 0) & (fl.kw <= fl.feeder_id.map(FEEDERS_DF.rated_kw) * 1.5)                   # impossible values -> NaN
print("impossible values set to NaN:", (~ok).sum()); fl["kw"] = fl["kw"].where(ok)
load = fl.pivot(index="ts", columns="feeder_id", values="kw").reindex(GRID)[FEEDERS]
est = pd.DataFrame(False, index=GRID, columns=FEEDERS)
for f in FEEDERS:
    load[f], est[f] = fill_short_gaps(load[f], 2)

# ---- outages (local IST) -> mask AFTER gap filling so we never interpolate across an outage
if MASK_OUTAGES:
    ev = pd.read_csv(f"{RAW}/outage_events.csv", parse_dates=["start_ts", "end_ts"]); masked = 0
    for r in ev.itertuples():
        hrs = pd.date_range(r.start_ts.floor("h"), r.end_ts.floor("h"), freq="h").intersection(GRID)
        masked += int(load.loc[hrs, r.feeder_id].notna().sum())
        load.loc[hrs, r.feeder_id] = np.nan; est.loc[hrs, r.feeder_id] = False
    print("outage hours masked:", masked)

# ---- weather (timezone IST: confirmed by the temperature peak at ~14:00 in every zone)
w = pd.read_csv(f"{RAW}/weather_raw.csv.gz")
w["ts"] = pd.to_datetime(w["timestamp"], format="%Y-%m-%d %H:%M")
w["temp_c"] = np.where(w.unit.str.upper() == "F", (w.temp - 32) * 5 / 9, w.temp)
w["temp_c"] = w["temp_c"].where(w.temp_c.between(5, 48))
w["humidity_pct"] = w["humidity_pct"].clip(0, 100)
w = w.drop_duplicates(["zone", "ts"], keep="last")
def wpiv(col):
    p = w.pivot(index="ts", columns="zone", values=col).reindex(GRID)[ZONES]
    return p.interpolate(limit_area="inside").ffill().bfill()      # weather is an input, not a target: imputing is OK
temp, hum = wpiv("temp_c"), wpiv("humidity_pct")
TEMP, HUM = temp.values.T.astype(np.float64), hum.values.T.astype(np.float64)   # (zones, T)

# ---- calendar (extended with GUESSED Oct-Dec 2024 holidays for the review period; VERIFY dates)
hol = pd.read_csv(f"{RAW}/holidays.csv", parse_dates=["date"])
EXTRA = ["2024-10-02", "2024-10-12", "2024-10-31", "2024-11-01", "2024-12-25"]
HOL = set(pd.to_datetime(list(hol.date) + EXTRA).date)
CAL_NP = np.column_stack([
    np.sin(2*np.pi*GRID.hour/24), np.cos(2*np.pi*GRID.hour/24),
    np.sin(2*np.pi*GRID.dayofweek/7), np.cos(2*np.pi*GRID.dayofweek/7),
    np.array([d in HOL for d in GRID.date], dtype=float)]).astype(np.float32)   # hsin,hcos,dsin,dcos,holiday
DOW_NP, HOUR_NP = GRID.dayofweek.values, GRID.hour.values

print("valid load share per feeder:\n", load.notna().mean().round(3).to_dict())
print("peak hour (IST) of mean load:", load.groupby(load.index.hour).mean().idxmax().to_dict())
print("peak hour (IST) of mean temp by zone (expect ~13-16):", temp.groupby(temp.index.hour).mean().idxmax().to_dict())

# %% Cell 4: arrays, windows and split (docs/decisions/0002, 0004)
def build_arrays(t0, t1, t2):
    """train: targets < t0 | val: [t0, t1) | test: [t1, t2). Scalers are fitted on the training period ONLY."""
    t0, t1, t2 = map(pd.Timestamp, (t0, t1, t2))
    i0, i1, i2 = [GRID.searchsorted(x) for x in (t0, t1, t2)]
    tr = load.iloc[:i0]; mu, sd = tr.mean().values, tr.std().values
    t_mu, t_sd, h_mu, h_sd = TEMP[:, :i0].mean(), TEMP[:, :i0].std(), HUM[:, :i0].mean(), HUM[:, :i0].std()
    X = np.zeros((F, T, 9), np.float32); FUT = np.zeros((F, T, 7), np.float32); Y = np.zeros((F, T), np.float32)
    for k, f in enumerate(FEEDERS):
        ld = ((load[f].values - mu[k]) / sd[k]).astype(np.float32)
        tp = ((TEMP[ZI[k]] - t_mu) / t_sd).astype(np.float32); hm = ((HUM[ZI[k]] - h_mu) / h_sd).astype(np.float32)
        X[k]   = np.column_stack([ld, tp, hm, CAL_NP, est[f].values.astype(np.float32)])   # 9 past features
        FUT[k] = np.column_stack([tp, hm, CAL_NP])                                         # 7 known-future features
        Y[k]   = ld
    # an origin t is valid if the input window and the 24 targets contain no NaN
    bad_x, bad_y = np.isnan(X).any(2), np.isnan(Y)
    cx = np.concatenate([np.zeros((F, 1)), np.cumsum(bad_x, 1)], 1); cy = np.concatenate([np.zeros((F, 1)), np.cumsum(bad_y, 1)], 1)
    t = np.arange(L - 1, T - H)
    ok = ((cx[:, t + 1] - cx[:, t + 1 - L]) == 0) & ((cy[:, t + H + 1] - cy[:, t + 1]) == 0)
    return dict(X=X, FUT=FUT, Y=Y, mu=mu, sd=sd, t_mu=t_mu, t_sd=t_sd, h_mu=h_mu, h_sd=h_sd,
                t=t, ok=ok, i0=i0, i1=i1, i2=i2)

def make_pairs(A, lo, hi, daily=False):
    """(feeder, origin) pairs whose 24 targets lie inside [lo, hi). daily=True keeps only 23:00 origins (next-day forecast)."""
    t, ok = A["t"], A["ok"]
    sel = (t + 1 >= lo) & (t + H < hi)
    if daily: sel &= HOUR_NP[t] == 23
    fi, ci = np.nonzero(ok[:, sel])
    return np.stack([fi, t[sel][ci]], 1)

class Windows:
    def __init__(self, A, pairs): self.A, self.f, self.t = A, pairs[:, 0], pairs[:, 1]
    def __len__(self): return len(self.f)
    def batch(self, idx):
        A, f, t = self.A, self.f[idx], self.t[idx]
        xi = t[:, None] + np.arange(-L + 1, 1)[None, :]; fi = t[:, None] + np.arange(1, H + 1)[None, :]
        return A["X"][f[:, None], xi], A["FUT"][f[:, None], fi], f, A["Y"][f[:, None], fi], t

def add_wx_noise(fut, A, rng, t_sigma=1.5, h_sigma=6.0):
    """Simulate day-ahead weather-forecast error (persistent bias + hourly jitter) on the known-future weather."""
    fut = fut.copy(); B, Hh, _ = fut.shape
    st, sh = t_sigma / A["t_sd"], h_sigma / A["h_sd"]
    fut[:, :, 0] += (rng.standard_normal((B, 1)) + 0.5 * rng.standard_normal((B, Hh))) * st
    fut[:, :, 1] += (rng.standard_normal((B, 1)) + 0.5 * rng.standard_normal((B, Hh))) * sh
    return fut.astype(np.float32)

# %% Cell 5: model and training (docs/decisions/0002, 0003)
class Forecaster(nn.Module):
    """Global GRU encoder + feeder embedding + direct 24-output head that also sees known-future features."""
    def __init__(s, n_in=9, n_fut=7, n_feeders=F, hid=96, emb=8, H=H, p=0.2):
        super().__init__()
        s.emb = nn.Embedding(n_feeders, emb)
        s.gru = nn.GRU(n_in + emb, hid, num_layers=2, batch_first=True, dropout=p)
        s.head = nn.Sequential(nn.Linear(hid + emb + H * n_fut, 256), nn.ReLU(), nn.Dropout(p), nn.Linear(256, H))
    def forward(s, x, fut, fid):
        e = s.emb(fid)
        out, _ = s.gru(torch.cat([x, e[:, None, :].expand(-1, x.size(1), -1)], -1))
        return s.head(torch.cat([out[:, -1], e, fut.flatten(1)], -1))

to_t = lambda a: torch.from_numpy(np.ascontiguousarray(a)).to(DEVICE)

@torch.no_grad()
def predict_gru(model, W, rng=None, bs=2048):
    model.eval(); out = []
    for i in range(0, len(W), bs):
        x, fut, f, y, t = W.batch(np.arange(i, min(i + bs, len(W))))
        if rng is not None: fut = add_wx_noise(fut, W.A, rng)
        out.append(model(to_t(x), to_t(fut), to_t(f).long()).cpu().numpy())
    return np.concatenate(out)

def train_gru(A, tr, va, epochs=30, patience=5, bs=512, lr=2e-3, hid=96, wx_noise=True, verbose=True):
    seed_all(); rng = np.random.default_rng(SEED)
    model = Forecaster(hid=hid).to(DEVICE)
    opt = torch.optim.AdamW(model.parameters(), lr=lr, weight_decay=1e-4)
    sched = torch.optim.lr_scheduler.ReduceLROnPlateau(opt, factor=0.5, patience=2)
    loss_fn = nn.HuberLoss(delta=1.0)
    best, best_state, bad, hist = 1e9, None, 0, []
    yv = np.concatenate([va.batch(np.arange(i, min(i + 4096, len(va))))[3] for i in range(0, len(va), 4096)])
    for ep in range(epochs):
        model.train(); perm = rng.permutation(len(tr)); tl = 0
        for i in range(0, len(perm), bs):
            x, fut, f, y, _ = tr.batch(perm[i:i + bs])
            if wx_noise: fut = add_wx_noise(fut, A, rng)
            loss = loss_fn(model(to_t(x), to_t(fut), to_t(f).long()), to_t(y))
            opt.zero_grad(); loss.backward(); nn.utils.clip_grad_norm_(model.parameters(), 1.0); opt.step()
            tl += loss.item() * len(f)
        val = float(np.abs(predict_gru(model, va) - yv).mean()); sched.step(val)
        hist.append((ep, tl / len(tr), val))
        if verbose: print(f"epoch {ep:02d} train_huber {tl/len(tr):.4f} val_MAE(scaled) {val:.4f} lr {opt.param_groups[0]['lr']:.1e}")
        if val < best - 1e-4: best, bad, best_state = val, 0, {k: v.detach().cpu().clone() for k, v in model.state_dict().items()}
        else:
            bad += 1
            if bad >= patience: break
    model.load_state_dict(best_state); return model, hist

# %% Cell 6: baselines, evaluation and experiment runner
def ridge_feats(x, fut, f, t):
    B = len(f)
    return np.hstack([x[:, -24:, 0],                      # same hours yesterday
                      x[:, :24, 0],                       # same hours last week
                      fut.reshape(B, -1),                 # known-future weather + calendar
                      np.eye(F, dtype=np.float32)[f],     # feeder
                      np.eye(7, dtype=np.float32)[DOW_NP[t + 1]]])   # target weekday

def fit_ridge(Wd, alpha=10.0):
    x, fut, f, y, t = Wd.batch(np.arange(len(Wd)))
    return Ridge(alpha=alpha).fit(ridge_feats(x, fut, f, t), y)       # daily (23:00) origins only

def eval_frame(A, W, model, ridge, seed=123):
    x, fut, f, y, t = W.batch(np.arange(len(W)))
    tt = t[:, None] + np.arange(1, H + 1)[None, :]
    mu, sd = A["mu"][f][:, None], A["sd"][f][:, None]
    inv = lambda a: np.clip(a * sd + mu, 0, None)
    fut_n = add_wx_noise(fut, A, np.random.default_rng(seed))
    P = {"gru": predict_gru(model, W), "gru_nwx": predict_gru(model, W, np.random.default_rng(seed)),
         "ridge": ridge.predict(ridge_feats(x, fut, f, t)), "ridge_nwx": ridge.predict(ridge_feats(x, fut_n, f, t)),
         "naive24": A["Y"][f[:, None], tt - 24], "naive168": A["Y"][f[:, None], tt - 168]}
    df = pd.DataFrame({"feeder": np.repeat(np.array(FEEDERS)[f], H), "origin_ts": GRID[t].repeat(H),
                       "target_ts": GRID[tt.ravel()], "actual": inv(y).ravel(),
                       "temp_c": TEMP[ZI[f][:, None], tt].ravel(), "is_holiday": CAL_NP[tt, 4].ravel() > 0,
                       **{k: inv(v).ravel() for k, v in P.items()}})
    return df.dropna(subset=["actual", "naive24", "naive168"])        # same rows for every model

def run_experiment(t0, t1, t2, epochs=30, hid=96, verbose=True):
    A = build_arrays(t0, t1, t2)
    tr, va = Windows(A, make_pairs(A, 0, A["i0"])), Windows(A, make_pairs(A, A["i0"], A["i1"]))
    trd, te = Windows(A, make_pairs(A, 0, A["i0"], daily=True)), Windows(A, make_pairs(A, A["i1"], A["i2"], daily=True))
    if verbose: print(f"windows  train {len(tr)}  val {len(va)}  | daily origins  train {len(trd)}  test {len(te)}")
    model, hist = train_gru(A, tr, va, epochs=epochs, hid=hid, verbose=verbose)
    ridge = fit_ridge(trd)
    return dict(A=A, model=model, ridge=ridge, hist=hist, df=eval_frame(A, te, model, ridge))

COLS = ["naive24", "naive168", "ridge", "gru", "ridge_nwx", "gru_nwx"]
wape = lambda g, c: float((g.actual - g[c]).abs().sum() / g.actual.sum() * 100)
def scores(g):
    return pd.DataFrame({c: {"WAPE_%": wape(g, c), "MAE_kW": (g.actual - g[c]).abs().mean(),
                             "RMSE_kW": np.sqrt(((g.actual - g[c]) ** 2).mean())} for c in COLS}).T.round(2)
def slice_table(df, key): return pd.DataFrame({k: {c: wape(g, c) for c in COLS} for k, g in df.groupby(key)}).T.round(2)

# %% Cell 9 (optional): rolling-origin evaluation, 6 retrains, ~15-30 min on a T4 (results: docs/forecast/rolling_origin.csv)
rows = []
for c in ["2024-04-01", "2024-05-01", "2024-06-01", "2024-07-01", "2024-08-01", "2024-09-01"]:
    c = pd.Timestamp(c)
    r = run_experiment(c - pd.Timedelta(days=30), c, min(c + pd.DateOffset(months=1), pd.Timestamp("2024-10-01")),
                       epochs=15, verbose=False)
    rows.append({"cutoff": c.date(), "days": r["df"].origin_ts.nunique(), **{k: wape(r["df"], k) for k in COLS}})
    print("done", c.date())
roll = pd.DataFrame(rows); display(roll.round(2)); display(roll[COLS].agg(["mean", "std"]).round(2))
gain = 1 - roll.gru / roll.ridge
print(f"GRU vs Ridge: mean relative gain {gain.mean():.1%}, wins in {(gain > 0).sum()}/{len(gain)} origins")

# %% FINAL: train the champion (data through Aug 2024, Sep 2024 holdout), report, export
import time, sys, shutil
EPOCHS      = 30
SEED_CHECK  = []      # e.g. [7, 123] -> trains extra models to measure seed-to-seed variance
TRAIN_END, VAL_END = "2024-09-01", "2024-09-30 23:00"

t0 = time.time()
A  = build_arrays(TRAIN_END, VAL_END, "2024-10-01")
tr = Windows(A, make_pairs(A, 0, A["i0"]));  va = Windows(A, make_pairs(A, A["i0"], A["i1"]))
final_model, hist = train_gru(A, tr, va, epochs=EPOCHS); final_model.eval()
train_secs = time.time() - t0
hist_df = pd.DataFrame(hist, columns=["epoch", "train_huber", "val_mae_scaled"])

hold    = Windows(A, make_pairs(A, A["i0"], A["i1"], daily=True))      # fixed gate holdout: daily 23:00 origins, Sep 2024
ridge_f = fit_ridge(Windows(A, make_pairs(A, 0, A["i0"], daily=True)))
dfh = eval_frame(A, hold, final_model, ridge_f)
metrics = {f"holdout_wape_{c}": wape(dfh, c) for c in COLS}; metrics["holdout_wape"] = metrics["holdout_wape_gru"]
print(metrics)

data_version = hashlib.sha256(np.nan_to_num(load.values, nan=-1).tobytes()).hexdigest()[:12]
MODEL_VERSION = f"gru-{data_version}"
OUT = "/content/export/champion"; shutil.rmtree("/content/export", ignore_errors=True); os.makedirs(OUT)
torch.save(final_model.state_dict(), f"{OUT}/gru_forecaster.pt")                  # WEIGHTS
json.dump({"model_version": MODEL_VERSION, "data_version": data_version, "L": L, "H": H, "feeders": FEEDERS,
           "zones": ZONES, "n_in": 9, "n_fut": 7, "hid": 96, "emb": 8,           # PARAMETERS: must equal Forecaster(...)
           "mu": A["mu"].tolist(), "sd": A["sd"].tolist(),                        # per-feeder load scaler (train only)
           "t_mu": float(A["t_mu"]), "t_sd": float(A["t_sd"]), "h_mu": float(A["h_mu"]), "h_sd": float(A["h_sd"]),
           "split": {"train_end": TRAIN_END, "holdout": "2024-09"}}, open(f"{OUT}/config.json", "w"), indent=2)
json.dump(metrics, open(f"{OUT}/metrics.json", "w"), indent=2)

X, FUT, Fi, Y, Tt = hold.batch(np.arange(len(hold)))                              # golden samples (first, holiday, last)
hol_idx = np.where(FUT[:, :, 6].max(1) > 0)[0]
pick = sorted({0, len(hold) - 1, *(hol_idx[:1].tolist())})
with torch.no_grad():
    o = final_model(to_t(X[pick]), to_t(FUT[pick]), to_t(Fi[pick]).long()).cpu().numpy()
np.savez(f"{OUT}/golden_sample.npz", x=X[pick], fut=FUT[pick], fid=Fi[pick].astype(np.int64), out=o)
json.dump([{"feeder": FEEDERS[int(Fi[i])], "origin_ts_IST": str(GRID[Tt[i]]),
            "kw_pred": (np.clip(o[j] * A["sd"][int(Fi[i])] + A["mu"][int(Fi[i])], 0, None)).round(3).tolist()}
           for j, i in enumerate(pick)], open(f"{OUT}/golden_meta.json", "w"))
dfh.to_csv(f"{OUT}/holdout_predictions.csv.gz", index=False, compression="gzip")
load.to_csv(f"{OUT}/clean_load_wide_IST.csv.gz", compression="gzip")
pd.DataFrame(TEMP.T, index=GRID, columns=ZONES).assign(**{f"hum_{z}": HUM[i] for i, z in enumerate(ZONES)}).to_csv(
    f"{OUT}/weather_wide_IST.csv.gz", compression="gzip")
hist_df.to_csv(f"{OUT}/training_history.csv", index=False)
shutil.make_archive("/content/champion", "zip", OUT); files.download("/content/champion.zip")
print("exported:", sorted(os.listdir(OUT)), "| version", MODEL_VERSION, "| train minutes", round(train_secs / 60, 1))

"""VERBATIM COPY of the defective linear-domain ESP code (rotation_s9.py before the P0 correction), kept only to reproduce the failure."""
import numpy as np
K_START = 5

# ============================================================================ Hook B: exactly-k conditional logit
def esp_prefix(w, k=K_START):
    """w: T x N (0 = padding). P[:, j, r] = e_r(w[:, :j])."""
    T, N = w.shape
    P = np.zeros((T, N + 1, k + 1))
    P[:, 0, 0] = 1.0
    for j in range(N):
        P[:, j + 1, 0] = 1.0
        P[:, j + 1, 1:] = P[:, j, 1:] + w[:, j, None] * P[:, j, :-1]
    return P


def esp_suffix(w, k=K_START):
    """S[:, j, r] = e_r(w[:, j:])."""
    return esp_prefix(w[:, ::-1], k)[:, ::-1, :]


def inclusion(w, k=K_START):
    """pi_i = w_i e_{k-1}(w_{-i}) / e_k(w), leave-one-out ESP by prefix x suffix (no cancellation)."""
    P, S = esp_prefix(w, k), esp_suffix(w, k)
    T, N = w.shape
    loo = np.zeros((T, N))
    for a in range(k):
        loo += P[:, :N, a] * S[:, 1:, k - 1 - a]
    ek = P[:, N, k]
    return w * loo / ek[:, None], ek


def cl_negll(beta, X, mask, y, k=K_START, l2=0.0):
    """X: T x N x p, mask: T x N bool (real candidates), y: T x N (1 = starter, exactly k per row)."""
    u = X @ beta
    u = np.where(mask, u, -np.inf)
    sh = np.max(u, axis=1, keepdims=True)
    w = np.where(mask, np.exp(u - sh), 0.0)
    pi, ek = inclusion(w, k)
    ll = (np.where(y > 0, u - sh, 0.0)).sum() - np.log(ek).sum()
    g = np.einsum("tn,tnp->p", y - pi, X)
    return -ll + 0.5 * l2 * beta @ beta, -g + l2 * beta


def cl_sample(w, U, k=K_START):
    """Exact conditional-Poisson draws. w: N (team), U: sims x N uniforms. Returns sims x N bool, exactly k ones."""
    N = len(w)
    S = esp_suffix(w[None, :], k)[0]                         # (N+1) x (k+1)
    sims = U.shape[0]
    r = np.full(sims, k)
    out = np.zeros((sims, N), bool)
    for j in range(N):
        num = w[j] * S[j + 1, np.maximum(r - 1, 0)]
        den = S[j, r]
        pr = np.where(r > 0, np.divide(num, den, out=np.zeros(sims), where=den > 0), 0.0)
        take = U[:, j] < pr
        out[:, j] = take
        r = r - take
    return out



# ==============================================================================
# Project: adsb-tesla-testbed - TESLA authentication for legacy ADS-B
# File:    src/tesla/key_chain.py
# Author:  André Melo, University of Coimbra - DEI
#          (Department of Informatics Engineering)
#
# Purpose: One-way key chain of TESLA (RFC 4082). Creates the chain used by
#          the sender, derives the MAC keys and lets the receiver check that a
#          disclosed key belongs to the chain.
#
# Used by: transmitter/simulator.py  chain_length, make_chain (one chain per aircraft)
#          tesla/frames.py           F_mac, KEY_BYTES (MAC computation)
#          tesla/receiver.py         F, verify_key, KEY_BYTES (key verification)
#
# How the chain works (RFC 4082, Section 3):
#
#   The sender picks a random last key K_N and computes the rest backwards
#   with a one-way function F:
#
#       K_i = F(K_{i+1})          K_N -> K_{N-1} -> ... -> K_1 -> K_0
#
#   K_0 is the commitment: it is given to the receivers in advance, over an
#   authenticated channel (here, the commitments_*.json file). Time is split
#   into N intervals and interval i uses key K_i. Since F cannot be inverted,
#   knowing K_0 ... K_i does not reveal K_{i+1}; but once K_i is disclosed,
#   anyone can check it by hashing it back to a key already trusted:
#
#       K_j = F^(i-j)(K_i)        for any j < i
#
#   The MACs are not computed with K_i itself but with a key derived from it
#   by a second one-way function F', so that the chain key and the MAC key
#   are never the same value:
#
#       K'_i = F'(K_i)
#
#   When the N intervals are used up, a new chain (with a new commitment) is
#   needed. In this testbed N is chosen to cover the whole run.
#
# Implementation choices:
#   - Keys are 128 bits (KEY_BYTES = 16).
#   - F and F' are SHA-256 truncated to 128 bits, with different prefixes
#     ("chain" and "mac") for domain separation, so F(k) != F'(k). RFC 4082
#     describes them as a PRF f keyed with k (F(k) = f_k(0), F'(k) = f'_k(1));
#     a domain-separated hash plays the same role here.
#
# WARNING - reproducible keys, not for real use:
#   make_chain() draws K_N from Python's `random` module with a fixed seed, so
#   every test run can be regenerated exactly. Since the seeds are public,
#   anyone can recompute the whole chain. A real deployment must draw K_N from
#   a cryptographically secure source and keep it secret.
#
#
# Use of AI: Claude was used as a coding assistant to write parts of the code.
# All code was reviewed, tested and validated by the author, who takes full 
# responsibility for it
# ==============================================================================


import hashlib
import hmac
import math
import random


KEY_BYTES = 16  # 128 bits


def F(k):
    """One-way function of the chain: K_i = F(K_{i+1}).

    SHA-256 of the prefix "chain" followed by the key, truncated to 128 bits.
    The prefix keeps F different from F_mac for the same key.
    """
    return hashlib.sha256(b"chain" + k).digest()[:KEY_BYTES]


def F_mac(k):
    """Derives the MAC key of an interval: K'_i = F'(K_i).

    Same construction as F, with the prefix "mac", so the key used in the MAC
    is never the chain key that is later disclosed.
    """
    return hashlib.sha256(b"mac" + k).digest()[:KEY_BYTES]


def chain_length(flight_duration_s, interval_s):
    """Number of intervals N needed to cover the run (one key per interval).

    Example: a 60 s run with 1 s intervals needs N = 60.
    """
    return math.ceil(flight_duration_s / interval_s)


def make_chain(seed, N):
    """Creates the key chain [K_0, K_1, ..., K_N] (N + 1 keys).

    seed  makes the chain reproducible 
    N     number of intervals, from chain_length()

    K_N is drawn first and the other keys are computed backwards with F.
    The returned list is indexed by interval: keys[i] = K_i, and keys[0]
    is the commitment given to the receivers.
    """
    keys = [None] * (N + 1)
    keys[N] = random.Random(seed).randbytes(KEY_BYTES)  # last key, K_N

    # K_{i-1} = F(K_i), from K_N down to K_0
    for i in range(N, 0, -1):
        keys[i-1] = F(keys[i])

    return keys


def verify_key(k_i, i, k_j, j):
    """Checks that a newly disclosed key belongs to the chain.

    k_i, i  key just received and its interval index (the new key)
    k_j, j  last key already trusted and its index, with j < i
            (at the start this is the commitment K_0, with j = 0)

    Applies F (i - j) times to k_i; the key is authentic if the result is
    k_j. Keys lost in between (j < m < i) do not matter, which is what makes
    TESLA tolerant to the loss of key-disclosure frames.
    """

    k = k_i
    for _ in range(i - j):
        k = F(k)
    return hmac.compare_digest(k, k_j)




#===========================================
# Self-test to check the chain logic 
#===========================================
if __name__ == "__main__":
    flight_duration_s = 60
    key_valid_time_s = 1
    N = chain_length(flight_duration_s, key_valid_time_s)

    keys = make_chain(10, N)
    print(keys)

    print(verify_key(keys[10], 10, keys[5], 5))
    
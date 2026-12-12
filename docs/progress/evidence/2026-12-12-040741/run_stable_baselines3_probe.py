
import hashlib
import json
import os
import sys
import time

CONTROL_MODE = "control-reversed-actions"
VALUES_SCHEMA = "textlayout.stable-baselines3-values.v1"
RUN_SCHEMA = "textlayout.stable-baselines3-run.v1"
ENGINE = "Stable Baselines3 PPO (seeded) on a deterministic 1-D placement env (CPU)"
VERSION_FIELD = "stable_baselines3_version"
PRIMARY_KEY = "return0"


def compute_values(inputs, mode):
    import os

    import gymnasium as gym
    import numpy as np
    import torch
    from gymnasium import spaces
    from stable_baselines3 import PPO
    from stable_baselines3.common.monitor import Monitor

    import stable_baselines3

    torch.set_num_threads(1)
    truth = inputs["truth"]
    target = int(truth["target"])
    horizon = int(truth["horizon"])

    class PlacementEnv(gym.Env):
        metadata = {}

        def __init__(self):
            self.action_space = spaces.Discrete(3)
            self.observation_space = spaces.Box(
                low=-3, high=3, shape=(1,), dtype=np.float32
            )
            self.pos = 0
            self.steps = 0

        def reset(self, *, seed=None, options=None):
            super().reset(seed=seed)
            self.pos = int(self.np_random.integers(-3, 2))
            self.steps = 0
            return np.array([self.pos], dtype=np.float32), {}

        def step(self, action):
            self.pos = max(-3, min(3, self.pos + int(action) - 1))
            self.steps += 1
            done = self.pos == target
            truncated = self.steps >= horizon
            reward = (float(truth["target_reward"]) if done else 0.0) + float(
                truth["step_reward"]
            )
            return np.array([self.pos], dtype=np.float32), reward, done, truncated, {}

    model = PPO(
        "MlpPolicy",
        Monitor(PlacementEnv()),
        seed=int(truth["seed"]),
        verbose=0,
        n_steps=64,
        batch_size=32,
        policy_kwargs=dict(net_arch=[32, 32]),
    )
    model.learn(int(truth["timesteps"]))

    def action_at(position):
        obs = np.array([position], dtype=np.float32)
        action, _ = model.predict(obs, deterministic=True)
        return int(action)

    deterministic_agreement = 1.0
    for position in range(-3, 4):
        if action_at(position) != action_at(position):
            deterministic_agreement = 0.0
    model.save("sb3_probe_model")
    try:
        loaded = PPO.load("sb3_probe_model")
        save_load_agreement = 1.0
        for position in range(-3, 4):
            obs = np.array([position], dtype=np.float32)
            loaded_action, _ = loaded.predict(obs, deterministic=True)
            if int(loaded_action) != action_at(position):
                save_load_agreement = 0.0
    finally:
        if os.path.exists("sb3_probe_model.zip"):
            os.remove("sb3_probe_model.zip")

    values = {
        "deterministic_agreement": deterministic_agreement,
        "save_load_agreement": save_load_agreement,
    }
    for i, start in enumerate(truth["starts"]):
        env = PlacementEnv()
        env.pos = int(start)
        obs = np.array([start], dtype=np.float32)
        total = 0.0
        steps = 0
        for _ in range(horizon):
            action = action_at(int(obs[0]))
            if mode != "probe":
                action = 2 - action
            obs, reward, done, truncated, _ = env.step(action)
            total += float(reward)
            steps += 1
            if done or truncated:
                break
        values[f"return{i}"] = total
        values[f"steps{i}"] = float(steps)
    return values, stable_baselines3.__version__


def main() -> int:
    started = time.perf_counter()
    input_path = sys.argv[1]
    mode = sys.argv[2] if len(sys.argv) > 2 else "probe"
    if mode not in ("probe", CONTROL_MODE):
        raise ValueError(f"unknown driver mode: {mode!r}")
    with open(input_path, encoding="utf-8") as handle:
        inputs = json.load(handle)
    values, version = compute_values(inputs, mode)
    values_name = inputs["values_file"] if mode == "probe" else inputs["control_values_file"]
    payload = {
        "schema": VALUES_SCHEMA,
        "mode": mode,
        "values": values,
    }
    with open(values_name, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, indent=2)
        handle.write("\n")
    digest = hashlib.sha256()
    with open(values_name, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    record = {
        "schema": RUN_SCHEMA,
        "mode": mode,
        "engine": ENGINE,
        VERSION_FIELD: version,
        "truth": inputs["truth"],
        "values": {
            "file": values_name,
            "bytes": os.path.getsize(values_name),
            "sha256": digest.hexdigest(),
        },
        "results": {
            "return_code": 0,
            "solver_success": True,
            "runtime_seconds": time.perf_counter() - started,
        },
        "gates": {"max_abs_error": float(inputs["gate_max_abs_error"])},
    }
    record_name = inputs["run_record"] if mode == "probe" else inputs["control_run_record"]
    with open(record_name, "w", encoding="utf-8") as handle:
        json.dump(record, handle, indent=2)
        handle.write("\n")
    print(f"{ENGINE}: mode={mode} primary={values[PRIMARY_KEY]!r}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

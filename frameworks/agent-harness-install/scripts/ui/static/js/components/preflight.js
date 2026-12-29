/**
 * SPDX-FileCopyrightText: (C) 2026 Intel Corporation
 * SPDX-License-Identifier: Apache-2.0
 *
 * Header status row (python, bash, docker, CPU/GPU/NPU, installed deployment, environment overrides) and the sudo help.
 */
'use strict';

const Preflight = (function () {
  const { $ } = Dom;
  const state = AppState.data;
  const AGENT_LABELS = { openclaw: 'OpenClaw', 'deepagents-code': 'Deep Agents Code', hermes: 'Hermes' };
  const LEVELS = { good: 'connected', bad: 'disconnected', '': 'idle' };

  // Validates the rule before installing it, so a typo cannot break sudo.
  const SUDO_GRANT = 'f=$(mktemp) && echo "$USER ALL=(ALL) NOPASSWD:ALL" > "$f" && sudo visudo -cf "$f" '
    + '&& sudo install -m 0440 -o root -g root "$f" /etc/sudoers.d/ahi-ui; rm -f "$f"';

  const chip = (text, level, tooltip) => StatusDot.create(LEVELS[level || ''], text, tooltip);

  function deploymentChip(deployment) {
    const label = (name) => AGENT_LABELS[name] || name;
    const parts = [];
    if (deployment.host_agents.length) parts.push(`${deployment.host_agents.map(label).join(', ')} on host`);
    if (deployment.openshell_agents.length) parts.push(`${deployment.openshell_agents.map(label).join(', ')} in OpenShell`);
    if (parts.length) return chip(`installed: ${parts.join(' + ')}`, 'good', 'Read from the installer state and the agent commands on this machine.');
    if (deployment.inference) return chip('installed: inference only', 'good', 'The model server is set up but no agent is installed.');
    return chip('no agent harness installed', '', 'This machine has no agent harness or inference deployment from this installer.');
  }

  // Steps that would call sudo for the current action and form, minus the ones a SKIP_* setting turns off.
  function sudoNeeds() {
    if (!state.preflight || !AppState.needsModel()) return [];
    const skipped = (key) => state.base[key] === '1';
    return Object.entries(state.preflight.sudo_steps || {}).filter(([key]) => !skipped(key)).map(([, why]) => why);
  }

  // What the model can run on, read from the machine that runs the installer.
  function hardwareChips(hardware) {
    if (!hardware) return [];
    const chips = [chip(hardware.cpu ? `cpu: ${hardware.cpu}` : 'cpu', 'good', 'Models run on the CPU when no Intel GPU is available.')];
    if (!hardware.detectable) {
      chips.push(chip('GPU and NPU not detectable here', '', 'The GPU and NPU are only looked up on Linux, the system the installer runs on.'));
      return chips;
    }
    chips.push(hardware.gpus
      ? chip(`Intel GPU${hardware.gpus > 1 ? ` (${hardware.gpus})` : ''}`, 'good', 'A model the installer serves on this machine runs on the GPU.')
      : chip('no Intel GPU', '', 'No Intel GPU render node was found, so a model served on this machine runs on the CPU.'));
    chips.push(hardware.npus
      ? chip(`Intel NPU${hardware.npus > 1 ? ` (${hardware.npus})` : ''}`, 'good', 'Detected, but the installer serves models on the GPU or CPU and does not use the NPU yet.')
      : chip('no Intel NPU', '', 'No Intel NPU device was found (or its driver is not loaded).'));
    return chips;
  }

  // The launch button stays off until the installer can start the chat UI (Open WebUI add-on); the hint says why.
  function renderChat(deployment) {
    const installed = !!deployment && !!(deployment.host_agents.length || deployment.openshell_agents.length);
    $('chat-hint').textContent = installed
      ? 'Opens a chat in your browser for the installed agent harness. This installer cannot start the chat UI yet.'
      : 'Work in progress.';
  }

  function render() {
    const info = state.preflight;
    const chips = [
      chip(`python ${info.python}`, 'good', 'Python running this UI server'),
      chip(info.bash ? 'bash' : 'bash missing', info.bash ? 'good' : 'bad'),
      chip(info.docker ? 'docker' : 'docker not installed yet', info.docker ? 'good' : ''),
      ...hardwareChips(info.hardware),
    ];
    if (info.is_root) chips.push(chip('running as root', 'bad'));
    const needs = sudoNeeds();
    $('sudo-help').hidden = !needs.length;
    $('sudo-why').textContent = `This run needs sudo to ${needs.join(', ')}, and this account needs a password for sudo. `
      + 'In a terminal on this machine, run this once to allow passwordless sudo for your user, then reload this page. '
      + 'Or install those prerequisites yourself with ./startup.sh and set the matching Skip options in the form.';
    if (info.deployment) chips.push(deploymentChip(info.deployment));
    renderChat(info.deployment);
    const proxies = info.env_overrides.filter((key) => /proxy$/i.test(key));
    const others = info.env_overrides.filter((key) => !/proxy$/i.test(key));
    if (proxies.length) {
      chips.push(chip('proxy from the server\'s environment', 'good',
        `Taken from the environment (${proxies.join(', ')}). It overrides the Proxy fields in the form, which is normal on a proxied network.`));
    }
    if (others.length) {
      chips.push(chip(`overridden by environment: ${others.join(', ')}`, 'bad',
        'These variables are set in the shell that started the UI and win over the form and profile values. Unset them and restart the UI to change them here.'));
    }
    $('preflight').replaceChildren(...chips);
  }

  // Cheap enough to repeat on every edit of the state directory name; the full preflight also runs sudo.
  async function refreshDeployment() {
    if (!state.preflight) return;
    const seq = ++state.deploymentSeq;
    const deployment = await ApiService.deployment(state.base.HARNESS_STATE_DIRNAME, state.base.HARNESS_SHIM_DIR);
    if (seq !== state.deploymentSeq) return;
    state.preflight.deployment = deployment;
    render();
  }

  async function load() {
    state.preflight = await ApiService.preflight();
    render();
    await refreshDeployment();
  }

  async function copySudoGrant() {
    try {
      await navigator.clipboard.writeText(SUDO_GRANT);
      $('sudo-copy').textContent = 'Copied';
    } catch (_) {
      window.getSelection().selectAllChildren($('sudo-grant'));
      $('sudo-copy').textContent = 'Selected: press Ctrl+C';
    }
  }

  function init() {
    $('sudo-grant').textContent = SUDO_GRANT;
    $('sudo-copy').addEventListener('click', copySudoGrant);
  }

  return { init, load, refreshDeployment, render };
})();

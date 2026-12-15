import fs from 'node:fs';
import { pathToFileURL } from 'node:url';

export function inspectGateway(info, procRoot = '/proc') {
  const endpoint = new URL(info.server);
  if (endpoint.hostname !== '127.0.0.1' || !endpoint.port) {
    throw new Error('The selected gateway must use a local IPv4 endpoint with an explicit port');
  }
  const port = Number(endpoint.port);
  const table = fs.readFileSync(`${procRoot}/net/tcp`, 'utf8').trim().split('\n').slice(1);
  const inodes = new Set(table.map(line => line.trim().split(/\s+/)).filter(fields => {
    const [address, value] = fields[1].split(':');
    return fields[3] === '0A' && parseInt(value, 16) === port && ['0100007F', '00000000'].includes(address);
  }).map(fields => fields[9]));
  if (!inodes.size) throw new Error('No matching local gateway listener');
  const gateways = [];
  for (const pid of fs.readdirSync(procRoot).filter(value => /^\d+$/.test(value))) {
    try {
      if (fs.readFileSync(`${procRoot}/${pid}/comm`, 'utf8').trim() !== 'openshell-gatew') continue;
      const descriptors = fs.readdirSync(`${procRoot}/${pid}/fd`);
      if (descriptors.some(fd => {
        try { return inodes.has(fs.readlinkSync(`${procRoot}/${pid}/fd/${fd}`).match(/^socket:\[(\d+)\]$/)?.[1]); }
        catch (error) { if (error.code === 'ENOENT') return false; throw error; }
      })) gateways.push(pid);
    } catch (error) {
      if (error.code !== 'ENOENT') throw error;
    }
  }
  if (gateways.length !== 1) throw new Error(`Expected one matching gateway process, found ${gateways.length}`);
  const pid = gateways[0];
  const status = fs.readFileSync(`${procRoot}/${pid}/status`, 'utf8');
  const checkStatus = (text, thread) => {
    const field = key => text.split('\n').find(line => line.startsWith(`${key}:`))?.split(/\s+/).slice(1);
    const uids = field('Uid');
    if (!uids || uids.length !== 4 || uids.some(uid => !/^\d+$/.test(uid) || uid === '0' || uid === '1500')) {
      throw new Error(`Gateway thread ${thread} is not a distinct, non-root identity`);
    }
    for (const name of ['CapEff', 'CapPrm', 'CapInh']) {
      const value = field(name)?.[0];
      if (!value || BigInt(`0x${value}`) !== 0n) throw new Error(`Gateway thread ${thread} ${name} is not empty`);
    }
    const bounding = field('CapBnd')?.[0], noNewPrivileges = field('NoNewPrivs')?.[0];
    if (!bounding || !/^[0-9a-f]+$/i.test(bounding) || !['0', '1'].includes(noNewPrivileges)) {
      throw new Error(`Missing gateway thread ${thread} capability bounding set or no-new-privileges status`);
    }
    return { uid: uids[1], bounding, noNewPrivileges };
  };
  const main = checkStatus(status, pid);
  const threads = fs.readdirSync(`${procRoot}/${pid}/task`).filter(value => /^\d+$/.test(value));
  if (!threads.includes(pid)) throw new Error('Gateway main thread is missing');
  for (const thread of threads) {
    try { checkStatus(fs.readFileSync(`${procRoot}/${pid}/task/${thread}/status`, 'utf8'), thread); }
    catch (error) { if (error.code !== 'ENOENT') throw error; }
  }
  return main;
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  const result = inspectGateway(JSON.parse(fs.readFileSync(0, 'utf8')));
  console.log(`Gateway UID ${result.uid}; effective, permitted and inheritable capabilities empty; bounding set ${result.bounding}; no-new-privileges ${result.noNewPrivileges}`);
}
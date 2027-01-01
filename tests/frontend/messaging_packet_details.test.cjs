const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function chat(response) {
    const shown = [];
    const requests = [];
    const window = { PacketDetailModal: { show: (packet, opts) => shown.push({ packet, opts }) } };
    const context = vm.createContext({
        window, console: { error() {} },
        fetch: async url => { requests.push(url); return response(); },
        document: { createElement: () => ({ setAttribute() {} }) },
    });
    vm.runInContext(fs.readFileSync(path.resolve(__dirname, '../../frontend/js/messaging_chat.js'), 'utf8')
        + '\nwindow.Chat = MessagingChat;', context);
    const view = Object.create(window.Chat.prototype);
    Object.assign(view, { _feedback: new Map(), _generation: 0, _esc: String,
        _messages: [{ id: 7, direction: 'received', packet_id: 'abc', node_name: 'Ann' }] });
    const notes = [];
    const bubble = { dataset: { msgId: '7' }, querySelector: () => null, appendChild: n => notes.push(n.textContent) };
    return { view, bubble, shown, requests, notes };
}

test('only received messages with a packet offer details', () => {
    const { view } = chat();
    const msg = { direction: 'received', timestamp: '2026-01-01T00:00:00Z', packet_id: 'abc', status: 'read' };
    assert.match(view._buildMetaHtml(msg), /class="msg-info"/);
    assert.match(view._buildMetaHtml({ ...msg, direction: 'overheard' }), /class="msg-info"/);
    assert.doesNotMatch(view._buildMetaHtml({ ...msg, packet_id: '' }), /msg-info/);
    assert.doesNotMatch(view._buildMetaHtml({ ...msg, direction: 'sent' }), /msg-info/);
});

test('opens the packet with readable node names', async () => {
    const packet = { source_id: '7d8b98a9', destination_id: 'ffffffff' };
    const { view, bubble, shown, requests } = chat(() => ({ ok: true, json: async () => packet }));
    await view._openPacketDetails(bubble);
    assert.deepEqual(requests, ['/api/messages/7/packet']);
    assert.equal(shown[0].packet, packet);
    assert.equal(shown[0].opts.formatNodeId('7d8b98a9'), 'Ann');
    assert.equal(shown[0].opts.formatNodeId('ffffffff'), 'Everyone');
});

test('explains expired packets and failures without opening the modal', async () => {
    const gone = chat(() => ({ ok: false, status: 404 }));
    await gone.view._openPacketDetails(gone.bubble);
    assert.match(gone.notes[0], /no longer stored/);
    const offline = chat(() => { throw new Error('offline'); });
    await offline.view._openPacketDetails(offline.bubble);
    assert.match(offline.notes[0], /Could not load/);
    assert.equal(gone.shown.length + offline.shown.length, 0);
});

test('a reply that arrives after switching conversations is ignored', async () => {
    let resolve;
    const { view, bubble, shown } = chat(() => new Promise(done => { resolve = done; }));
    const pending = view._openPacketDetails(bubble);
    view._generation++;
    resolve({ ok: true, json: async () => ({}) });
    await pending;
    assert.equal(shown.length, 0);
});

test('offers a traceroute to the sender only when it can run', async () => {
    const packet = { source_id: '7d8b98a9', protocol: 'meshtastic', hop_count: 4 };
    const open = async (canTraceroute, extra = {}) => {
        const { view, bubble, shown } = chat(() => ({ ok: true, json: async () => ({ ...packet, ...extra }) }));
        const calls = [];
        Object.assign(view, { canTraceroute, onTraceroute: (...args) => calls.push(args) });
        await view._openPacketDetails(bubble);
        return { action: shown[0].opts.onTraceroute, calls };
    };
    const { action, calls } = await open(() => true);
    action();
    assert.deepEqual(calls, [['7d8b98a9', 4]]);
    assert.equal((await open(() => false)).action, null);
    assert.equal((await open(undefined)).action, null);
    assert.equal((await open(() => true, { protocol: 'meshcore' })).action, null);
});

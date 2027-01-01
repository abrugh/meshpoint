const { test } = require('node:test');
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

function chat() {
    const window = { MeshpointDisplayUnits: {
        formatDistanceKm: km => km == null ? null : `${km} km` } };
    const context = vm.createContext({ window });
    vm.runInContext(fs.readFileSync(path.resolve(__dirname, '../../frontend/js/messaging_chat.js'), 'utf8')
        + '\nwindow.Chat = MessagingChat;', context);
    const view = Object.create(window.Chat.prototype);
    view._feedback = new Map();
    view._esc = String;
    return view;
}

const text = html => html.replace(/<[^>]*>/g, '');

test('shows hops and distance only when known', () => {
    const view = chat();
    const show = msg => text(view._buildPathHtml({ direction: 'received', ...msg }));
    assert.equal(show({ hops: 0 }), ' · Direct');
    assert.equal(show({ hops: 1, distance_km: 4 }), ' · 1 hop · 4 km');
    assert.equal(show({ hops: 3 }), ' · 3 hops');
    assert.equal(show({ distance_km: 0 }), ' · 0 km');
    assert.equal(show({ hops: 2, via: 'Roof', distance_km: 4 }), ' · 2 hops · via Roof · 4 km');
    assert.equal(show({}), '');
    assert.equal(show({ direction: 'sent', hops: 2 }), '');
});

test('a stronger copy replaces the route and an update without one keeps it', () => {
    const view = chat();
    let removed = 0;
    let added = '';
    const meta = {
        querySelector: sel => sel === '.msg-path' ? { remove: () => { removed++; } } : null,
        insertAdjacentHTML: (_, html) => { added = html; },
    };
    view._messagesEl = { querySelector: () => ({ querySelector: () => meta }) };
    view.updateBubbleSignal('abc', -80, 5, 2, { hops: 1, distance_km: 4 });
    assert.equal(removed, 1);
    assert.match(text(added), /1 hop · 4 km/);
    view.updateBubbleSignal('abc', -80, 5, 3, {});
    assert.equal(removed, 1);
    assert.doesNotMatch(added, /msg-path/);
});

test('relay names are escaped', () => {
    const view = chat();
    view._esc = () => 'ESCAPED';
    assert.match(view._buildPathHtml({ direction: 'received', hops: 1, via: '<b>' }), /via ESCAPED</);
});

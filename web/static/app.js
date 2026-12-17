// Sword x Staff — guild website
// Each panel has a load() function that asks the server for data and draws it.
(function () {
  'use strict';

  // =================================================================
  // SHARED HELPERS
  // =================================================================
  const $ = (id) => document.getElementById(id);
  const toastEl = $('toast');
  let toastTimer = null;

  function toast(text, isError) {
    toastEl.textContent = text;
    toastEl.classList.toggle('error', !!isError);
    toastEl.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => toastEl.classList.remove('show'), 3500);
  }

  // Talks to our Flask server, which forwards to the bot
  async function api(method, path, body) {
    const resp = await fetch(path, {
      method,
      headers: body ? { 'Content-Type': 'application/json' } : {},
      body: body ? JSON.stringify(body) : undefined,
    });
    let data = {};
    try { data = await resp.json(); } catch (e) { /* no body */ }
    if (resp.status === 401) {
      window.location.href = '/login';
      throw new Error('Session expired');
    }
    if (!resp.ok) throw new Error(data.message || `Error ${resp.status}`);
    return data;
  }

  // Creates an element. Text always goes through textContent, so names can never inject HTML.
  function el(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text != null) node.textContent = text;
    return node;
  }

  function button(label, className, onClick) {
    const b = el('button', `btn ${className}`, label);
    b.type = 'button';
    b.addEventListener('click', onClick);
    return b;
  }

  // First click shows "Sure?", second click within 3 s does it. Avoids accidents.
  function confirmButton(label, className, onConfirm) {
    const b = el('button', `btn ${className}`, label);
    b.type = 'button';
    let timer = null;
    b.addEventListener('click', () => {
      if (!b.classList.contains('confirming')) {
        b.classList.add('confirming');
        b.textContent = 'Sure?';
        timer = setTimeout(() => { b.classList.remove('confirming'); b.textContent = label; }, 3000);
        return;
      }
      clearTimeout(timer);
      b.classList.remove('confirming');
      b.textContent = label;
      onConfirm(b);
    });
    return b;
  }

  // Runs an action while disabling the button, and shows errors as a toast
  async function withBusy(btn, fn) {
    if (btn) btn.disabled = true;
    try { return await fn(); }
    catch (e) { toast(e.message, true); }
    finally { if (btn) btn.disabled = false; }
  }

  function person(name, sub, avatar) {
    const wrap = el('div', 'person');
    if (avatar) {
      const img = el('img');
      img.src = avatar; img.alt = ''; img.loading = 'lazy';
      wrap.append(img);
    } else {
      wrap.append(el('div', 'initial', (name || '?').charAt(0).toUpperCase()));
    }
    const who = el('div', 'who');
    who.append(el('strong', null, name));
    if (sub) who.append(el('span', null, sub));
    wrap.append(who);
    return wrap;
  }

  function emptyRow(list, text) {
    list.append(el('li', 'plaque empty', text));
  }

  const numberFmt = new Intl.NumberFormat('en-GB');
  function fmtPower(v) {
    if (v == null) return '—';
    if (v >= 1e6) return (v / 1e6).toFixed(2) + '\u00a0M';
    if (v >= 1e3) return (v / 1e3).toFixed(1) + '\u00a0K';
    return numberFmt.format(Math.round(v));
  }

  function fmtDate(isoText) {
    if (!isoText) return '—';
    return new Date(isoText).toLocaleString('en-GB', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit' });
  }

  function fmtRemaining(isoText) {
    const ms = new Date(isoText) - Date.now();
    if (ms <= 0) return 'ending…';
    const min = Math.ceil(ms / 60000);
    const d = Math.floor(min / 1440), h = Math.floor((min % 1440) / 60), m = min % 60;
    if (d) return `${d} d ${h} h left`;
    if (h) return `${h} h ${m} min left`;
    return `${m} min left`;
  }

  // Colours per class (like in the game). Unknown classes get a colour from the spare list.
  const CLASS_COLORS = { knight: '#e8892b', duelist: '#d8402a', sorcerer: '#3f7fe0', sage: '#3aa35e' };
  const SPARE_COLORS = ['#8e5bd8', '#c9953a', '#2aa3a3', '#c24d8c', '#6b7a8f'];
  const extraColors = {};
  function classColor(name) {
    if (!name) return '#8a8f99';
    const key = name.trim().toLowerCase();
    if (CLASS_COLORS[key]) return CLASS_COLORS[key];
    if (!extraColors[key]) extraColors[key] = SPARE_COLORS[Object.keys(extraColors).length % SPARE_COLORS.length];
    return extraColors[key];
  }
  function classPill(name) {
    const pill = el('span', 'class-pill', name || 'No class');
    pill.style.background = classColor(name);
    return pill;
  }

  // =================================================================
  // MEMBERS (shared by several panels; loaded once and reused for a minute)
  // =================================================================
  let members = [];
  let membersLoadedAt = 0;

  function memberLabel(m) {
    return m.display_name === m.username ? m.display_name : `${m.display_name} (@${m.username})`;
  }

  async function loadMembers(force) {
    if (!force && Date.now() - membersLoadedAt < 60000 && members.length) return members;
    const data = await api('GET', '/api/members');
    members = data.members || [];
    membersLoadedAt = Date.now();
    if (data.lembot_error) toast(`Lembot isn't responding, power and class data may be missing (${data.lembot_error})`, true);

    // Suggestions for every "Type their name…" box
    const options = $('memberOptions');
    options.replaceChildren();
    members.slice().sort((a, b) => a.display_name.localeCompare(b.display_name)).forEach((m) => {
      const opt = el('option');
      opt.value = memberLabel(m);
      options.append(opt);
    });
    return members;
  }

  // Turns what was typed in a search box into a member (or shows an error)
  function pickMember(input) {
    const typed = input.value.trim().toLowerCase();
    const found = members.find((m) => memberLabel(m).toLowerCase() === typed)
      || members.find((m) => m.display_name.toLowerCase() === typed || m.username.toLowerCase() === typed);
    if (!found) {
      toast("I can't find that member. Pick them from the list that appears as you type.", true);
      input.focus();
      return null;
    }
    return found;
  }

  const memberById = (id) => members.find((m) => m.id === id);
  const nameOf = (m) => m.game_name || m.display_name;


  // =================================================================
  // WHO AM I
  // =================================================================
  const ME = document.body.dataset.userId;
  const IS_OFFICER = document.body.dataset.officer === 'true';

  function fmtLocalTime(isoText) {
    return new Date(isoText).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
  }

  function fmtChange(v) {
    if (v == null) return 'no data yet';
    if (v === 0) return '±0';
    return `${v > 0 ? '▲ +' : '▼ −'}${fmtPower(Math.abs(v))}`;
  }

  // =================================================================
  // MY PROFILE
  // =================================================================
  const profile = {
    chart: null,
    data: null,

    async load() {
      const data = await api('GET', '/api/me');
      profile.data = data;
      if (data.lembot_error) toast(`Lembot isn't responding, your stats may be missing (${data.lembot_error})`, true);

      $('meAvatar').src = data.avatar || '/static/logo.png';
      $('meName').textContent = data.game_name || data.display_name;
      const sub = $('meSub');
      sub.replaceChildren(classPill(data.class));
      if (data.game_name && data.game_name !== data.display_name) sub.append(el('span', 'me-discord', `Discord: ${data.display_name}`));
      if (data.is_officer) sub.append(el('span', 'me-officer', 'Officer'));

      $('mePower').textContent = fmtPower(data.power);
      $('meRank').textContent = data.rank ? `#${data.rank} of ${data.ranked_count}` : '—';
      $('meLevel').textContent = data.level || '—';
      for (const [id, v] of [['meWeek', data.change_7d], ['meMonth', data.change_30d]]) {
        const node = $(id);
        node.textContent = fmtChange(v);
        node.className = v > 0 ? 'up' : v < 0 ? 'down' : 'flat';
      }

      // Pre-fill the forms with the current values (only if you're not typing in them)
      const fill = { statPower: data.power_text, statClass: data.class, statLevel: data.level, statName: data.game_name };
      Object.entries(fill).forEach(([id, v]) => { if (document.activeElement !== $(id)) $(id).value = v || ''; });

      profile.renderActivity(data);
      profile.renderChart(data.points || []);
    },

    renderActivity(data) {
      const boss = $('meBoss');
      boss.replaceChildren(el('h3', 'activity-title', 'Guild boss'));
      boss.append(el('p', null, data.boss_slot
        ? `You're signed up for the ${fmtLocalTime(data.boss_slot.start)} slot (your time). You'll get a ping before it starts.`
        : "You're not signed up for the guild boss yet."));
      boss.append(button(data.boss_slot ? 'Change my slot' : 'Pick a time', 'btn-gold btn-small', () => show('boss')));

      const t = $('meTournament');
      t.replaceChildren(el('h3', 'activity-title', '4v4 tournament'));
      t.append(el('p', null, data.tournament_signed_up ? "You're signed up for the next 4v4." : "You're not signed up for the 4v4."));
      if (data.tournament_invites) t.append(el('p', 'invite-alert', `📨 You have ${data.tournament_invites} team invitation${data.tournament_invites > 1 ? 's' : ''} waiting!`));
      t.append(button('Go to 4vs4', 'btn-gold btn-small', () => show('tournament')));
    },

    renderChart(points) {
      const hint = $('meHint');
      if (typeof Chart === 'undefined') { hint.textContent = 'Loading chart…'; setTimeout(() => profile.renderChart(points), 400); return; }
      hint.textContent = points.length < 2 ? "Your line will appear once there are at least 2 days of data. Keep your power up to date!" : '';
      const labels = points.map((p) => new Date(p[0] + 'T12:00:00').toLocaleDateString('en-GB', { day: 'numeric', month: 'short' }));
      const values = points.map((p) => p[1]);
      if (profile.chart) {
        profile.chart.data.labels = labels;
        profile.chart.data.datasets[0].data = values;
        profile.chart.update();
        return;
      }
      profile.chart = new Chart($('meChart'), {
        type: 'line',
        data: { labels, datasets: [{ label: 'Power', data: values, borderColor: '#2f5fa8', backgroundColor: 'rgba(47,95,168,.15)', fill: true, borderWidth: 3, tension: 0.25, pointRadius: 3 }] },
        options: {
          responsive: true, maintainAspectRatio: false,
          plugins: { legend: { display: false }, tooltip: { callbacks: { label: (c) => fmtPower(c.parsed.y) } } },
          scales: {
            x: { ticks: { color: '#5a4128', font: { weight: 'bold' } }, grid: { color: 'rgba(107,74,34,.15)' } },
            y: { ticks: { color: '#5a4128', font: { weight: 'bold' }, callback: (v) => fmtPower(v) }, grid: { color: 'rgba(107,74,34,.2)' } },
          },
        },
      });
    },

    init() {
      document.querySelectorAll('.stat-form').forEach((form) => {
        form.addEventListener('submit', (ev) => {
          ev.preventDefault();
          const input = form.querySelector('input');
          const value = input.value.trim();
          if (!value) return;
          withBusy(form.querySelector('button'), async () => {
            const res = await api('PUT', '/api/me/stats', { field: form.dataset.field, value });
            toast(`Saved: ${res.saved}`);
            input.blur();
            membersLoadedAt = 0; // ranking and classes will reload with the new value
            await profile.load();
          });
        });
      });
    },
  };

  // =================================================================
  // BOSS (everyone can join; officers can also edit times and move people)
  // =================================================================
  const boss = {
    async load() {
      const [data] = await Promise.all([api('GET', '/api/boss'), IS_OFFICER ? loadMembers() : null]);
      boss.render(data);
    },

    async join(slotId, btn) {
      await withBusy(btn, async () => {
        boss.render(await api('POST', '/api/me/boss', { slot_id: slotId }));
        toast(slotId ? "You're in! You'll get a ping in Discord before it starts." : "You've left the boss schedule.");
      });
    },

    render(data) {
      if ($('bossNotice')) $('bossNotice').hidden = !!data.panel_ready;
      $('bossIntro').textContent = `Pick the time you'll join. You can only be in one slot. We'll ping you in Discord ${data.reminder_minutes} minutes before it starts. Times are shown in your local time.`;

      if (IS_OFFICER) {
        $('bossReminder').value = data.reminder_minutes;
        $('bossTz').textContent = `Officers edit times in ${data.timezone.replace('_', ' ')} time.`;
        const select = $('bossSlot');
        select.replaceChildren();
        data.slots.forEach((s, i) => {
          const opt = el('option', null, `Slot ${i + 1} (${s.time})`);
          opt.value = s.id;
          select.append(opt);
        });
      }

      const grid = $('slotGrid');
      grid.replaceChildren();
      data.slots.forEach((slot, i) => {
        const mine = data.my_slot === slot.id;
        const card = el('div', `plaque slot-card${mine ? ' mine' : ''}`);
        const head = el('div', 'slot-head');
        head.append(el('h2', null, `Slot ${i + 1}`));
        head.append(el('div', 'slot-local', fmtLocalTime(slot.start)));
        card.append(head);

        if (IS_OFFICER) {
          const row = el('label', 'slot-edit');
          row.append(document.createTextNode(`Server time (${data.timezone.split('/').pop().replace('_', ' ')}): `));
          const time = el('input', 'input slot-time');
          time.type = 'time'; time.value = slot.time;
          time.setAttribute('aria-label', `Server time for slot ${i + 1}`);
          row.append(time);
          card.append(row);
        }

        card.append(el('div', 'slot-count', `${slot.people.length} signed up`));
        card.append(mine
          ? button("You're in · Leave", 'btn-wood btn-small', (ev) => boss.join(null, ev.currentTarget))
          : button(data.my_slot ? 'Move me here' : 'Join this time', 'btn-green btn-small', (ev) => boss.join(slot.id, ev.currentTarget)));

        const ul = el('ul');
        if (!slot.people.length) ul.append(el('li', null, 'Nobody yet'));
        slot.people.forEach((p) => {
          const li = el('li', p.id === ME ? 'me' : null);
          li.append(person(p.display_name, p.id === ME ? 'You' : null, p.avatar));
          if (IS_OFFICER) {
            const move = el('select', 'input');
            move.setAttribute('aria-label', `Change slot for ${p.display_name}`);
            data.slots.forEach((s, j) => {
              const opt = el('option', null, `Slot ${j + 1}`);
              opt.value = s.id; opt.selected = s.id === slot.id;
              move.append(opt);
            });
            const out = el('option', null, 'Remove'); out.value = '';
            move.append(out);
            move.addEventListener('change', () => withBusy(move, async () => {
              boss.render(await api('POST', '/api/boss/move', { user_id: p.id, slot_id: move.value || null }));
            }));
            li.append(move);
          }
          ul.append(li);
        });
        card.append(ul);
        grid.append(card);
      });
    },

    init() {
      if (!IS_OFFICER) return;
      $('bossSave').addEventListener('click', (ev) => withBusy(ev.currentTarget, async () => {
        const times = [...document.querySelectorAll('#slotGrid .slot-time')].map((i) => i.value);
        boss.render(await api('PUT', '/api/boss/settings', { times, reminder_minutes: Number($('bossReminder').value) }));
        toast('Times saved. The Discord panel has been updated.');
      }));
      $('bossAddForm').addEventListener('submit', async (ev) => {
        ev.preventDefault();
        const m = pickMember($('bossWho'));
        if (!m) return;
        await withBusy(ev.submitter, async () => {
          boss.render(await api('POST', '/api/boss/move', { user_id: m.id, slot_id: $('bossSlot').value }));
          $('bossWho').value = '';
        });
      });
    },
  };

  // =================================================================
  // 4V4 TOURNAMENT (sign up, player-made teams with invites, balanced final teams)
  // =================================================================
  const tournament = {
    data: null,

    async load() {
      const [data] = await Promise.all([api('GET', '/api/tournament'), IS_OFFICER ? loadMembers() : null]);
      tournament.render(data);
    },

    // Runs an action and redraws with the fresh data the bot sends back
    act(btn, method, path, body, message) {
      return withBusy(btn, async () => {
        tournament.render(await api(method, path, body));
        if (message) toast(message);
      });
    },

    render(data) {
      tournament.data = data;
      if ($('tournamentNotice')) $('tournamentNotice').hidden = !!data.panel_ready;
      const size = data.team_size || 4;
      const byId = Object.fromEntries((data.signups || []).map((p) => [p.id, p]));

      // ---- My sign-up ----
      const joinBox = $('myJoinBox');
      joinBox.replaceChildren(data.signed_up
        ? confirmButton("You're signed up · Leave the event", 'btn-wood', (b) => tournament.act(b, 'POST', '/api/me/tournament', { join: false }, "You've left the tournament."))
        : button('Sign me up', 'btn-green', (ev) => tournament.act(ev.currentTarget, 'POST', '/api/me/tournament', { join: true }, "You're in! Create a team or wait to be placed in one.")));

      // ---- Create a team / my invitations ----
      const teamBox = $('myTeamBox');
      teamBox.replaceChildren();
      if (data.signed_up && !data.my_custom_team) {
        const box = el('div', 'plaque form-box');
        box.append(el('label', null, 'Create your own team'));
        const form = el('form', 'inline-form wide');
        const name = el('input', 'input');
        name.maxLength = 32; name.placeholder = 'Team name (optional)'; name.setAttribute('aria-label', 'Team name');
        const go = el('button', 'btn btn-gold btn-small', 'Create');
        go.type = 'submit';
        form.append(name, go);
        form.addEventListener('submit', (ev) => {
          ev.preventDefault();
          tournament.act(go, 'POST', '/api/me/team/create', { name: name.value.trim() }, 'Team created! Now invite players from the sign-up list.');
        });
        box.append(form, el('small', 'form-note', `You'll be the captain. Invite up to ${size - 1} players.`));
        teamBox.append(box);
      }
      if ((data.my_invites || []).length) {
        const box = el('div', 'plaque form-box invites-box');
        box.append(el('label', null, `📨 Invitations (${data.my_invites.length})`));
        data.my_invites.forEach((inv) => {
          const row = el('div', 'invite-row');
          row.append(el('div', 'invite-text', `${inv.captain} invited you to ${inv.team_name} (${inv.members}/${size})`));
          const actions = el('div', 'actions');
          actions.append(
            button('Accept', 'btn-green btn-small', (ev) => tournament.act(ev.currentTarget, 'POST', '/api/me/invite/accept', { team_id: inv.team_id }, `You joined ${inv.team_name}!`)),
            button('Decline', 'btn-red btn-small', (ev) => tournament.act(ev.currentTarget, 'POST', '/api/me/invite/decline', { team_id: inv.team_id }, 'Invitation declined.')),
          );
          row.append(actions);
          box.append(row);
        });
        teamBox.append(box);
      }

      // ---- Sign-up list ----
      const signups = data.signups || [];
      const inTeams = signups.filter((p) => p.custom_team).length;
      $('signupCount').textContent = `${signups.length} signed up · ${inTeams} in player-made teams · ${signups.length - inTeams} free`;
      const ul = $('signupList');
      ul.replaceChildren();
      if (!signups.length) emptyRow(ul, 'Nobody has signed up yet.');
      signups.forEach((p) => {
        const row = el('li', `plaque row${p.id === ME ? ' me' : ''}`);
        row.append(person(p.display_name, `${fmtPower(p.power)} · ${p.class || 'no class'}${p.custom_team ? ' · ' + p.custom_team : ''}`, p.avatar));
        if (IS_OFFICER) {
          row.append(confirmButton('Remove', 'btn-red btn-small', (b) => tournament.act(b, 'POST', '/api/tournament/remove', { user_id: p.id })));
        } else {
          row.append(el('span', `free-tag${p.custom_team ? ' taken' : ''}`, p.custom_team ? 'in a team' : 'free'));
        }
        ul.append(row);
      });

      // ---- Player-made teams ----
      const cg = $('customGrid');
      cg.replaceChildren();
      const customs = data.custom_teams || [];
      if (!customs.length) {
        cg.append(el('div', 'plaque empty small', data.signed_up
          ? 'No player-made teams yet. Create one from the panel on the right!'
          : 'No player-made teams yet.'));
      }
      customs.forEach((t) => {
        const mine = t.id === data.my_custom_team;
        const captain = mine && data.i_am_captain;
        const total = t.members.reduce((sum, p) => sum + (p.power || 0), 0);
        const card = el('div', `plaque team-card custom${mine ? ' mine' : ''}`);
        const h = el('h3', null, mine ? `${t.name} · Your team` : t.name);
        h.append(el('span', null, `${t.members.length}/${size}`));
        card.append(h);

        const list = el('ul');
        t.members.forEach((p) => {
          const canKick = captain && p.id !== ME;
          const li = el('li', IS_OFFICER || canKick ? 'tools' : null);
          li.append(person(p.display_name, p.id === t.captain ? '👑 Captain' : p.class, p.avatar), el('span', 'pw', fmtPower(p.power)));
          if (IS_OFFICER || canKick) {
            const tools = el('div', 'actions tools-row');
            if (IS_OFFICER) tools.append(tournament.moveSelect(p, t, customs, size));
            if (canKick) {
              tools.append(confirmButton('✕ Remove', 'btn-red btn-mini', (b) => tournament.act(b, 'POST', '/api/me/team/kick', { user_id: p.id }, `${p.display_name} was removed from the team.`)));
            } else if (IS_OFFICER) {
              tools.append(confirmButton('✕ Remove', 'btn-red btn-mini', (b) => tournament.act(b, 'POST', '/api/tournament/team/move', { user_id: p.id, team_id: '' }, `${p.display_name} was removed from the team (still signed up).`)));
            }
            li.append(tools);
          }
          list.append(li);
        });
        t.invites.forEach((p) => {
          const li = el('li', 'pending');
          li.append(person(p.display_name, 'Invited · waiting', p.avatar));
          if (captain) li.append(button('Cancel', 'btn-wood btn-mini', (ev) => tournament.act(ev.currentTarget, 'POST', '/api/me/team/cancel-invite', { user_id: p.id })));
          list.append(li);
        });
        for (let i = t.members.length + t.invites.length; i < size; i++) list.append(el('li', 'slot-empty', 'Empty slot'));
        card.append(list);
        card.append(el('div', 'team-total', `Team power: ${fmtPower(total)}`));

        // Captain: invite a free player
        if (captain && t.members.length + t.invites.length < size) {
          const free = (data.free_players || []).filter((id) => id !== ME && !t.invites.some((p) => p.id === id));
          const form = el('form', 'inline-form wide');
          const select = el('select', 'input');
          select.setAttribute('aria-label', 'Player to invite');
          const first = el('option', null, free.length ? 'Choose a player…' : 'No free players to invite');
          first.value = '';
          select.append(first);
          free.forEach((id) => {
            const p = byId[id];
            if (!p) return;
            const opt = el('option', null, `${p.display_name} · ${fmtPower(p.power)}`);
            opt.value = id;
            select.append(opt);
          });
          const inviteBtn = el('button', 'btn btn-gold btn-small', 'Invite');
          inviteBtn.type = 'submit';
          inviteBtn.disabled = !free.length;
          form.append(select, inviteBtn);
          form.addEventListener('submit', (ev) => {
            ev.preventDefault();
            if (!select.value) return;
            const who = byId[select.value];
            tournament.act(inviteBtn, 'POST', '/api/me/team/invite', { user_id: select.value }, `Invitation sent to ${who ? who.display_name : 'the player'}. They'll get a ping in Discord.`);
          });
          card.append(form);
        }

        const actions = el('div', 'actions');
        if (captain) actions.append(confirmButton('Disband team', 'btn-red btn-small', (b) => tournament.act(b, 'POST', '/api/me/team/disband', {}, 'Team disbanded.')));
        else if (mine) actions.append(confirmButton('Leave team', 'btn-wood btn-small', (b) => tournament.act(b, 'POST', '/api/me/team/leave', {}, "You've left the team.")));
        if (IS_OFFICER && !captain) actions.append(confirmButton('Delete (officer)', 'btn-red btn-small', (b) => tournament.act(b, 'POST', '/api/tournament/team/delete', { team_id: t.id }, 'Team deleted.')));
        if (actions.children.length) card.append(actions);
        cg.append(card);
      });

      // ---- Final teams ----
      const grid = $('teamGrid');
      grid.replaceChildren();
      const teams = data.teams || [];
      if (!teams.length) {
        grid.append(el('div', 'plaque empty small', IS_OFFICER
          ? 'Press "Generate final teams" when sign-ups close. Full player-made teams are kept, unfinished ones are completed, and everyone else is balanced by power.'
          : 'The final teams will appear here when the officers make them.'));
      } else {
        const totals = teams.map((t) => t.reduce((sum, p) => sum + (p.power || 0), 0));
        teams.forEach((team, i) => {
          const mine = data.my_team === i;
          const name = (data.team_names || [])[i] || `Team ${i + 1}`;
          const card = el('div', `plaque team-card${mine ? ' mine' : ''}`);
          const h = el('h3', null, mine ? `${name} · Your team` : name);
          h.append(el('span', null, fmtPower(totals[i])));
          const list = el('ul');
          team.forEach((p) => {
            const li = el('li', IS_OFFICER ? 'tools' : null);
            li.append(person(p.display_name, p.class, p.avatar), el('span', 'pw', fmtPower(p.power)));
            if (IS_OFFICER) {
              const tools = el('div', 'actions tools-row');
              tools.append(
                tournament.swapSelect(p, i, teams, data.reserves || [], data.team_names || []),
                confirmButton('✕ Remove', 'btn-red btn-mini', (b) => tournament.act(b, 'POST', '/api/tournament/final/move', { user_id: p.id, dest: 'reserves' }, `${p.display_name} moved to the reserves.`)),
              );
              li.append(tools);
            }
            list.append(li);
          });
          for (let k = team.length; k < size; k++) list.append(el('li', 'slot-empty', 'Empty slot'));
          card.append(h, list);
          if (IS_OFFICER && team.length < size) card.append(tournament.fillSelect(i, teams, data.reserves || [], data.team_names || []));
          if (IS_OFFICER) {
            card.append(confirmButton('🏆 Mark as winner', 'btn-gold btn-small', (b) => tournament.act(b, 'POST', '/api/tournament/winner', { team: i }, `${name} added to the Hall of fame and announced in Discord.`)));
          }
          grid.append(card);
        });
        const gap = Math.max(...totals) - Math.min(...totals);
        const note = el('p', 'balance-note', `Gap between the strongest and weakest team: ${fmtPower(gap)}`);
        note.style.gridColumn = '1 / -1';
        grid.append(note);
      }
      const reserves = data.reserves || [];
      $('reserveBox').hidden = !reserves.length || !teams.length;
      $('reserveBox').textContent = `Reserves: ${reserves.map((p) => p.display_name).join(', ')}`;
      if ($('teamsPublish')) $('teamsPublish').disabled = !teams.length;
    },

    // Officers: move a player-made team member to another team, or leave them free
    moveSelect(p, team, customs, size) {
      const select = el('select', 'input mini-select');
      select.setAttribute('aria-label', `Move ${p.display_name}`);
      const first = el('option', null, 'Move…'); first.value = '__';
      select.append(first);
      customs.filter((o) => o.id !== team.id && o.members.length < size).forEach((o) => {
        const opt = el('option', null, `→ ${o.name} (${o.members.length}/${size})`);
        opt.value = o.id;
        select.append(opt);
      });
      const free = el('option', null, '→ No team (free)'); free.value = '';
      select.append(free);
      select.addEventListener('change', () => {
        if (select.value === '__') return;
        const dest = customs.find((o) => o.id === select.value);
        tournament.act(select, 'POST', '/api/tournament/team/move', { user_id: p.id, team_id: select.value },
          dest ? `${p.display_name} moved to ${dest.name}.` : `${p.display_name} is now free (still signed up).`);
      });
      return select;
    },

    // Officers: swap a final-team player with someone in another team or a reserve (sizes stay the same)
    swapSelect(p, teamIndex, teams, reserves, names) {
      const select = el('select', 'input mini-select');
      select.setAttribute('aria-label', `Swap ${p.display_name}`);
      const first = el('option', null, 'Swap…'); first.value = '';
      select.append(first);
      teams.forEach((team, j) => {
        if (j === teamIndex) return;
        const group = el('optgroup');
        group.label = names[j] || `Team ${j + 1}`;
        team.forEach((o) => {
          const opt = el('option', null, `${o.display_name} · ${fmtPower(o.power)}`);
          opt.value = o.id;
          group.append(opt);
        });
        select.append(group);
      });
      if (reserves.length) {
        const group = el('optgroup');
        group.label = 'Reserves';
        reserves.forEach((o) => {
          const opt = el('option', null, `${o.display_name} · ${fmtPower(o.power)}`);
          opt.value = o.id;
          group.append(opt);
        });
        select.append(group);
      }
      select.addEventListener('change', () => {
        if (!select.value) return;
        tournament.act(select, 'POST', '/api/tournament/final/swap', { a: p.id, b: select.value }, `${p.display_name} swapped.`);
      });
      return select;
    },

    // Officers: put a reserve (or a player from another team) into a final team that has an empty slot
    fillSelect(teamIndex, teams, reserves, names) {
      const select = el('select', 'input');
      select.setAttribute('aria-label', 'Add a player to this team');
      const first = el('option', null, 'Add a player…'); first.value = '';
      select.append(first);
      const addGroup = (label, players) => {
        if (!players.length) return;
        const group = el('optgroup');
        group.label = label;
        players.forEach((o) => {
          const opt = el('option', null, `${o.display_name} · ${fmtPower(o.power)}`);
          opt.value = o.id;
          group.append(opt);
        });
        select.append(group);
      };
      addGroup('Reserves', reserves);
      teams.forEach((team, j) => { if (j !== teamIndex) addGroup(`From ${names[j] || `Team ${j + 1}`}`, team); });
      select.addEventListener('change', () => {
        if (!select.value) return;
        tournament.act(select, 'POST', '/api/tournament/final/move', { user_id: select.value, dest: teamIndex }, 'Player added to the team.');
      });
      return select;
    },

    init() {
      if (!IS_OFFICER) return;
      $('teamsGenerate').addEventListener('click', (ev) => tournament.act(ev.currentTarget, 'POST', '/api/tournament/generate', null, 'Final teams generated. If you like them, post them to Discord.'));
      $('teamsPublish').addEventListener('click', (ev) => withBusy(ev.currentTarget, async () => {
        await api('POST', '/api/tournament/publish');
        toast('Teams posted to Discord.');
      }));
      const reset = confirmButton('Start a new tournament', 'btn-red', (b) => tournament.act(b, 'POST', '/api/tournament/reset', null, 'All teams cleared. Everyone is still signed up.'));
      reset.id = 'tournamentReset';
      $('tournamentReset').replaceWith(reset);
      const clear = confirmButton('Also remove all sign-ups', 'btn-wood btn-small', (b) => tournament.act(b, 'POST', '/api/tournament/clear-signups', null, 'Everything cleared, sign-ups included.'));
      clear.id = 'signupsClear';
      $('signupsClear').replaceWith(clear);
      $('signupAddForm').addEventListener('submit', async (ev) => {
        ev.preventDefault();
        const m = pickMember($('signupWho'));
        if (!m) return;
        await tournament.act(ev.submitter, 'POST', '/api/tournament/add', { user_id: m.id });
        $('signupWho').value = '';
      });
    },
  };

  // =================================================================
  // GUIDES
  // =================================================================
  const guides = {
    list: [],
    filter: 'All',

    async load() {
      const data = await api('GET', '/api/guides');
      guides.list = data.guides || [];
      guides.render();
    },

    render() {
      const cats = ['All', ...new Set(guides.list.map((g) => g.category))];
      if (!cats.includes(guides.filter)) guides.filter = 'All';
      const filters = $('guideFilters');
      filters.replaceChildren();
      if (guides.list.length) {
        cats.forEach((c) => {
          const b = button(c, 'btn-wood btn-small', () => { guides.filter = c; guides.render(); });
          b.setAttribute('aria-pressed', String(c === guides.filter));
          filters.append(b);
        });
      }
      if ($('guideCategories')) {
        $('guideCategories').replaceChildren(...cats.slice(1).map((c) => { const o = el('option'); o.value = c; return o; }));
      }

      const grid = $('guideGrid');
      grid.replaceChildren();
      const shown = guides.list.filter((g) => guides.filter === 'All' || g.category === guides.filter);
      if (!shown.length) {
        grid.append(el('div', 'plaque empty', IS_OFFICER
          ? 'No guides yet. Add the first one with the form below.'
          : 'No guides yet. The officers will add them soon.'));
        return;
      }
      shown.forEach((g) => {
        const card = el('article', 'plaque guide-card');
        const open = el('button', 'guide-open');
        open.type = 'button';
        open.setAttribute('aria-label', `Open guide: ${g.title}`);
        if (g.has_image) {
          const img = el('img', 'guide-thumb');
          img.src = `/guide-image/${g.id}`; img.alt = ''; img.loading = 'lazy';
          open.append(img);
        } else {
          open.append(el('div', 'guide-thumb placeholder', g.title.charAt(0).toUpperCase()));
        }
        open.addEventListener('click', () => guides.open(g));
        card.append(open);
        const info = el('div', 'guide-info');
        info.append(el('span', 'guide-cat', g.category), el('h3', null, g.title));
        if (g.body) info.append(el('p', null, g.body.length > 110 ? g.body.slice(0, 110) + '…' : g.body));
        card.append(info);
        if (IS_OFFICER) {
          card.append(confirmButton('Delete', 'btn-red btn-small', (b) => withBusy(b, async () => {
            guides.list = (await api('POST', '/api/guides/delete', { id: g.id })).guides || [];
            guides.render();
            toast('Guide deleted.');
          })));
        }
        grid.append(card);
      });
    },

    open(g) {
      $('dialogTitle').textContent = g.title;
      $('dialogMeta').textContent = `${g.category} · added by ${g.author} · ${fmtDate(g.created_at)}`;
      const img = $('dialogImg');
      img.hidden = !g.has_image;
      if (g.has_image) img.src = `/guide-image/${g.id}`;
      $('dialogBody').textContent = g.body || '';
      $('guideDialog').showModal();
    },

    init() {
      $('dialogClose').addEventListener('click', () => $('guideDialog').close());
      $('guideDialog').addEventListener('click', (ev) => { if (ev.target === $('guideDialog')) $('guideDialog').close(); });
      if (!IS_OFFICER) return;
      $('guideForm').addEventListener('submit', async (ev) => {
        ev.preventDefault();
        const file = $('guideImage').files[0];
        if (file && file.size > 5 * 1024 * 1024) { toast('The image is too big (5 MB max).', true); return; }
        await withBusy(ev.submitter, async () => {
          const image = file ? await new Promise((res, rej) => {
            const r = new FileReader();
            r.onload = () => res(r.result);
            r.onerror = () => rej(new Error("Couldn't read the image."));
            r.readAsDataURL(file);
          }) : null;
          const data = await api('POST', '/api/guides', {
            title: $('guideTitle').value.trim(), category: $('guideCategory').value.trim(), body: $('guideBody').value.trim(), image,
          });
          guides.list = data.guides || [];
          guides.filter = 'All';
          guides.render();
          $('guideForm').reset();
          toast('Guide published.');
        });
      });
    },
  };

  // =================================================================
  // HALL OF FAME
  // =================================================================
  const hall = {
    icons: { strongest: '👑', climber_week: '🚀', climber_month: '⛰️', growth: '📈' },

    async load() {
      const [data] = await Promise.all([api('GET', '/api/hall-of-fame'), IS_OFFICER ? loadMembers() : null]);
      hall.render(data);
    },

    render(data) {
      const auto = $('hallAuto');
      auto.replaceChildren();
      if (!data.auto.length) auto.append(el('div', 'plaque empty', 'The legends will appear here once members set their power and a few days of history are saved.'));
      data.auto.forEach((a) => {
        const card = el('div', `plaque hall-card${a.person.id === ME ? ' mine' : ''}`);
        card.append(el('div', 'hall-icon', hall.icons[a.key] || '🏅'), el('h3', null, a.title));
        const img = a.person.avatar ? Object.assign(el('img', 'hall-avatar'), { src: a.person.avatar, alt: '' }) : el('div', 'hall-avatar initial', a.person.display_name.charAt(0));
        card.append(img, el('div', 'hall-name', a.person.display_name));
        card.append(el('div', 'hall-value', a.kind === 'percent' ? `+${a.value.toFixed(1)}%` : a.kind === 'gain' ? `+${fmtPower(a.value)}` : fmtPower(a.value)));
        auto.append(card);
      });

      const champs = $('hallChampions');
      champs.replaceChildren();
      if (!data.champions.length) emptyRow(champs, 'No 4v4 champions yet. Officers mark the winning team in the 4vs4 tab.');
      data.champions.forEach((c) => {
        const row = el('li', 'plaque row champ-row');
        row.append(el('div', 'champ-date', `🏆 ${fmtDate(c.date)}`));
        const who = el('div', 'champ-team');
        c.players.forEach((p) => who.append(person(p.display_name, null, p.avatar)));
        row.append(who, el('div', 'pw', c.team_power ? fmtPower(c.team_power) : ''));
        champs.append(row);
      });

      const awards = $('hallAwards');
      awards.replaceChildren();
      if (!data.awards.length) emptyRow(awards, 'No special awards yet.');
      data.awards.forEach((a) => {
        const row = el('li', `plaque row award-row${a.person.id === ME ? ' me' : ''}`);
        const info = el('div', 'award-info');
        info.append(el('strong', 'award-title', `🏅 ${a.title}`), person(a.person.display_name, a.note || fmtDate(a.date), a.person.avatar));
        row.append(info);
        if (IS_OFFICER) {
          row.append(confirmButton('Remove', 'btn-red btn-small', (b) => withBusy(b, async () => {
            hall.render(await api('POST', '/api/hall-of-fame/awards/delete', { id: a.id }));
          })));
        } else {
          row.append(el('span'));
        }
        awards.append(row);
      });
    },

    init() {
      if (!IS_OFFICER) return;
      $('awardForm').addEventListener('submit', async (ev) => {
        ev.preventDefault();
        const m = pickMember($('awardWho'));
        if (!m) return;
        await withBusy(ev.submitter, async () => {
          hall.render(await api('POST', '/api/hall-of-fame/awards', { title: $('awardTitle').value.trim(), user_id: m.id, note: $('awardNote').value.trim() }));
          $('awardForm').reset();
          toast(`Award given to ${m.display_name}.`);
        });
      });
    },
  };

  // =================================================================
  // 2. POWER (power history chart + ranking)
  // =================================================================
  const power = {
    history: {},
    selected: null, // Set of user ids drawn on the chart
    rangeDays: 30,
    chart: null,
    palette: ['#2f5fa8', '#c9442c', '#3f9a2e', '#8e5bd8', '#d9a63e', '#2aa3a3', '#c24d8c', '#6b4a22'],

    async load() {
      const [data] = await Promise.all([api('GET', '/api/power-history'), loadMembers()]);
      power.history = data.history || {};
      if (!power.selected) {
        // Start with the 5 strongest players selected
        power.selected = new Set(members.filter((m) => m.power != null)
          .sort((a, b) => b.power - a.power).slice(0, 5).map((m) => m.id));
      }
      power.renderPlayers();
      power.renderChart();
      power.renderRanking();
    },

    playerName(id) {
      const m = memberById(id);
      return m ? nameOf(m) : ((power.history[id] && power.history[id].name) || id);
    },

    renderPlayers() {
      const box = $('powerPlayers');
      const filter = $('powerSearch').value.trim().toLowerCase();
      box.replaceChildren();
      const ids = Object.keys(power.history)
        .filter((id) => power.playerName(id).toLowerCase().includes(filter))
        .sort((a, b) => power.playerName(a).localeCompare(power.playerName(b)));
      if (!ids.length) {
        box.append(el('p', 'hint-light', Object.keys(power.history).length
          ? 'Nobody matches your search.'
          : 'No history yet. It will fill up by itself every day.'));
        return;
      }
      const order = power.chartIds();
      ids.forEach((id) => {
        const label = el('label', 'check');
        const cb = el('input');
        cb.type = 'checkbox';
        cb.checked = power.selected.has(id);
        cb.addEventListener('change', () => {
          if (cb.checked) power.selected.add(id); else power.selected.delete(id);
          power.renderPlayers();
          power.renderChart();
        });
        label.append(cb);
        const idx = order.indexOf(id);
        if (idx >= 0) {
          const sw = el('span', 'swatch');
          sw.style.background = power.palette[idx % power.palette.length];
          label.append(sw);
        }
        label.append(document.createTextNode(power.playerName(id)));
        box.append(label);
      });
    },

    chartIds() {
      return [...power.selected].filter((id) => power.history[id]);
    },

    renderChart() {
      const hint = $('powerHint');
      if (typeof Chart === 'undefined') { hint.textContent = 'Loading chart…'; setTimeout(power.renderChart, 400); return; }

      const cutoff = power.rangeDays ? new Date(Date.now() - power.rangeDays * 86400000).toISOString().slice(0, 10) : '';
      const ids = power.chartIds();
      const dates = [...new Set(ids.flatMap((id) => power.history[id].points.map((p) => p[0])))]
        .filter((d) => d >= cutoff).sort();

      const datasets = ids.map((id, i) => {
        const byDate = Object.fromEntries(power.history[id].points);
        const color = power.palette[i % power.palette.length];
        return {
          label: power.playerName(id),
          data: dates.map((d) => (d in byDate ? byDate[d] : null)),
          borderColor: color, backgroundColor: color,
          borderWidth: 3, pointRadius: dates.length > 40 ? 0 : 3, tension: 0.25, spanGaps: true,
        };
      });

      hint.textContent = !ids.length ? 'Tick players in the list on the right to see them here.'
        : dates.length < 2 ? 'Not many days saved yet: the line will appear once there are at least 2 days of data.' : '';

      const labels = dates.map((d) => new Date(d + 'T12:00:00').toLocaleDateString('en-GB', { day: 'numeric', month: 'short' }));
      if (power.chart) {
        power.chart.data.labels = labels;
        power.chart.data.datasets = datasets;
        power.chart.update();
        return;
      }
      power.chart = new Chart($('powerChart'), {
        type: 'line',
        data: { labels, datasets },
        options: {
          responsive: true, maintainAspectRatio: false,
          interaction: { mode: 'index', intersect: false },
          plugins: {
            legend: { labels: { color: '#2a1d0e', font: { family: 'Alegreya Sans', weight: 'bold', size: 14 } } },
            tooltip: { callbacks: { label: (c) => `${c.dataset.label}: ${fmtPower(c.parsed.y)}` } },
          },
          scales: {
            x: { ticks: { color: '#5a4128', font: { weight: 'bold' } }, grid: { color: 'rgba(107,74,34,.15)' } },
            y: { ticks: { color: '#5a4128', font: { weight: 'bold' }, callback: (v) => fmtPower(v) }, grid: { color: 'rgba(107,74,34,.2)' } },
          },
        },
      });
    },

    renderRanking() {
      const tbody = $('powerRanking');
      tbody.replaceChildren();
      const weekAgo = new Date(Date.now() - 7 * 86400000).toISOString().slice(0, 10);
      const ranked = members.filter((m) => m.power != null).sort((a, b) => b.power - a.power);
      if (!ranked.length) {
        const tr = el('tr'); const td = el('td', null, 'Nobody has set their power yet.'); td.colSpan = 5; tr.append(td); tbody.append(tr);
        return;
      }
      ranked.forEach((m, i) => {
        const points = (power.history[m.id] && power.history[m.id].points) || [];
        const old = [...points].reverse().find((p) => p[0] <= weekAgo); // last value from 7 or more days ago
        const tr = el('tr');
        tr.append(el('td', 'pos', i + 1));
        const tdName = el('td'); tdName.append(person(nameOf(m), m.display_name !== nameOf(m) ? m.display_name : null, m.avatar)); tr.append(tdName);
        const tdClass = el('td'); tdClass.append(classPill(m.class)); tr.append(tdClass);
        tr.append(el('td', 'num', fmtPower(m.power)));
        if (old) {
          const diff = m.power - old[1];
          const pct = old[1] ? (diff / old[1]) * 100 : 0;
          tr.append(el('td', `num ${diff > 0 ? 'up' : diff < 0 ? 'down' : 'flat'}`,
            `${diff > 0 ? '▲ +' : diff < 0 ? '▼ −' : ''}${fmtPower(Math.abs(diff))} (${pct.toFixed(1)}%)`));
        } else {
          tr.append(el('td', 'num flat', 'no data yet'));
        }
        tbody.append(tr);
      });
    },

    init() {
      $('powerSearch').addEventListener('input', power.renderPlayers);
      const rangeButtons = document.querySelectorAll('#panel-power [data-range]');
      rangeButtons.forEach((b) => {
        b.addEventListener('click', () => {
          power.rangeDays = Number(b.dataset.range);
          rangeButtons.forEach((o) => o.setAttribute('aria-pressed', String(o === b)));
          power.renderChart();
        });
      });
      if ($('powerSnapshot')) $('powerSnapshot').addEventListener('click', (ev) => withBusy(ev.currentTarget, async () => {
        const data = await api('POST', '/api/power-history/snapshot');
        power.history = data.history || {};
        await loadMembers(true);
        power.renderPlayers(); power.renderChart(); power.renderRanking();
        toast("Today's snapshot saved.");
      }));
    },
  };

  // =================================================================
  // 3. CLASSES (class distribution)
  // =================================================================
  const classes = {
    chart: null,

    async load() {
      await loadMembers();
      const groups = {};
      const missing = [];
      members.forEach((m) => {
        if (!m.class) { missing.push(m); return; }
        const key = m.class.trim();
        (groups[key] = groups[key] || []).push(m);
      });
      const entries = Object.entries(groups).sort((a, b) => b[1].length - a[1].length);
      const withClass = members.length - missing.length;
      $('classTotal').textContent = `${withClass} of ${members.length} members have a class`;

      const grid = $('classCards');
      grid.replaceChildren();
      if (!entries.length) grid.append(el('div', 'plaque empty', 'Nobody has set their class yet.'));
      entries.forEach(([name, list]) => {
        const color = classColor(name);
        const card = el('div', 'plaque class-card');
        const head = el('div', 'cc-head');
        const title = el('div', 'cc-name', name); title.style.color = color;
        const num = el('div', 'cc-num', list.length); num.style.color = color;
        head.append(title, num);
        const bar = el('div', 'cc-bar'); const fill = el('span');
        fill.style.width = `${(list.length / withClass) * 100}%`; fill.style.background = color; bar.append(fill);
        const powers = list.map((m) => m.power).filter((p) => p != null);
        const avg = powers.length ? powers.reduce((a, b) => a + b, 0) / powers.length : null;
        const meta = el('div', 'cc-meta', `${Math.round((list.length / withClass) * 100)}% of the guild · avg power ${fmtPower(avg)}`);
        const names = el('div', 'cc-names', list.map(nameOf).sort((a, b) => a.localeCompare(b)).join(', '));
        card.append(head, bar, meta, names);
        grid.append(card);
      });

      const ul = $('classMissing');
      ul.replaceChildren();
      if (!missing.length) ul.append(el('li', 'muted', 'Everyone has a class.'));
      missing.sort((a, b) => a.display_name.localeCompare(b.display_name)).forEach((m) => ul.append(el('li', null, m.display_name)));

      classes.renderChart(entries);
    },

    renderChart(entries) {
      if (typeof Chart === 'undefined') { setTimeout(() => classes.renderChart(entries), 400); return; }
      const data = {
        labels: entries.map((e) => e[0]),
        datasets: [{ data: entries.map((e) => e[1].length), backgroundColor: entries.map((e) => classColor(e[0])), borderColor: '#f3e3bd', borderWidth: 4 }],
      };
      if (classes.chart) { classes.chart.data = data; classes.chart.update(); return; }
      classes.chart = new Chart($('classChart'), {
        type: 'doughnut',
        data,
        options: {
          responsive: true, maintainAspectRatio: false, cutout: '55%',
          plugins: { legend: { position: 'right', labels: { color: '#2a1d0e', font: { family: 'Alegreya Sans', weight: 'bold', size: 16 } } } },
        },
      });
    },

    init() {},
  };

  // =================================================================
  // OFFICERS: APPLICATIONS (queue)
  // =================================================================
  const queue = {
    accepted: 0,
    rejected: 0,
    busy: false,

    async load() {
      if (queue.busy) return;
      try {
        const data = await api('GET', '/api/queue');
        queue.render(data.queue || []);
        $('queueNote').textContent = 'Updated ' + new Date().toLocaleTimeString('en-GB', { hour: '2-digit', minute: '2-digit' });
      } catch (e) {
        $('queueNote').textContent = 'No connection to the bot';
        throw e;
      }
    },

    render(list) {
      $('statQueue').textContent = list.length;
      const ol = $('queueList');
      ol.replaceChildren();
      if (!list.length) return emptyRow(ol, 'The queue is empty. Add someone from the panel on the right.');
      list.forEach((name, i) => {
        const row = el('li', 'plaque row');
        row.append(el('div', 'pos', i + 1), el('div', 'avatar', name.charAt(0).toUpperCase()), el('div', 'name', name));
        const actions = el('div', 'actions');
        const accept = confirmButton('Accept', 'btn-green', () => queue.decide(name, 'accept', row));
        const reject = confirmButton('Reject', 'btn-red', () => queue.decide(name, 'reject', row));
        accept.setAttribute('aria-label', `Accept ${name}`);
        reject.setAttribute('aria-label', `Reject ${name}`);
        actions.append(accept, reject);
        row.append(actions);
        ol.append(row);
      });
    },

    async decide(name, action, row) {
      queue.busy = true;
      row.classList.add('leaving');
      row.querySelectorAll('button').forEach((b) => { b.disabled = true; });
      try {
        const data = await api('POST', `/api/queue/${action}`, { name });
        const ok = action === 'accept';
        if (ok) { queue.accepted += 1; $('statAccepted').textContent = queue.accepted; }
        else { queue.rejected += 1; $('statRejected').textContent = queue.rejected; }
        toast(ok ? `${name} accepted. It was announced in the channel.` : `${name} rejected and removed from the queue.`);
        const log = $('queueLog');
        const placeholder = log.querySelector('.muted');
        if (placeholder) placeholder.remove();
        const li = el('li');
        li.append(el('span', ok ? 'ok' : 'no', ok ? 'Accepted: ' : 'Rejected: '), document.createTextNode(name));
        log.prepend(li);
        while (log.children.length > 8) log.lastChild.remove();
        queue.render(data.queue || []);
      } catch (e) {
        toast(e.message, true);
        row.classList.remove('leaving');
        row.querySelectorAll('button').forEach((b) => { b.disabled = false; });
      } finally {
        queue.busy = false;
      }
    },

    init() {
      $('queueAddForm').addEventListener('submit', async (ev) => {
        ev.preventDefault();
        const input = $('queueAddName');
        const name = input.value.trim();
        if (!name) return;
        await withBusy(ev.submitter, async () => {
          const data = await api('POST', '/api/queue', { name });
          input.value = '';
          toast(`${name} added to the queue.`);
          queue.render(data.queue || []);
        });
        input.focus();
      });
    },
  };

  // =================================================================
  // OFFICERS: MODERATION (active mutes)
  // =================================================================
  const moderation = {
    async load() {
      const [data, former] = await Promise.all([api('GET', '/api/mutes'), api('GET', '/api/former'), loadMembers()]);
      moderation.render(data);
      moderation.renderFormer(former);
    },

    renderFormer(data) {
      const list = data.former || [];
      $('formerNote').textContent = `${list.length} former ${list.length === 1 ? 'member' : 'members'}`;
      const ul = $('formerList');
      ul.replaceChildren();
      if (!list.length) emptyRow(ul, 'Nobody has been marked as having left the guild.');
      list.forEach((f) => {
        const row = el('li', 'plaque row row-2');
        const sub = [`Removed ${fmtDate(f.at)}`, f.by ? `by ${f.by === 'website' ? 'the website' : f.by}` : null, f.reason,
          f.in_server ? 'still in Discord' : 'not in Discord'].filter(Boolean).join(' · ');
        row.append(person(f.name || f.id, sub, null));
        row.append(confirmButton('Restore', 'btn-green btn-small', (b) => withBusy(b, async () => {
          moderation.renderFormer(await api('POST', '/api/former/restore', { user_id: f.id }));
          membersLoadedAt = 0;
          toast(`${f.name} is back in the guild data.`);
        })));
        ul.append(row);
      });
      const pending = data.pending_cleanup || 0;
      $('cleanupText').textContent = !data.list_ready
        ? 'The bot is still loading the member list. Try again in a minute.'
        : pending
          ? `${pending} ${pending === 1 ? 'person who left Discord still has' : 'people who left Discord still have'} data saved. This also runs by itself every 6 hours.`
          : 'Nothing to clean: everyone who left Discord has already been removed. This runs by itself every 6 hours.';
      $('cleanupBtn').disabled = !pending || !data.list_ready;
    },

    render(data) {
      const active = data.active || [];
      const ul = $('muteList');
      ul.replaceChildren();
      $('muteNote').textContent = `${active.length} ${active.length === 1 ? 'person muted' : 'people muted'}`;
      if (!active.length) emptyRow(ul, 'Nobody is muted right now.');
      active.forEach((m) => {
        const row = el('li', 'plaque row row-3');
        row.append(person(m.display_name, `until ${fmtDate(m.until)}`, m.avatar));
        const cd = el('span', 'countdown', fmtRemaining(m.until));
        cd.dataset.until = m.until;
        row.append(cd);
        row.append(confirmButton('Unmute', 'btn-green', (b) => withBusy(b, async () => {
          moderation.render(await api('POST', '/api/mutes/remove', { user_id: m.id }));
          toast(`${m.display_name} can talk again.`);
        })));
        ul.append(row);
      });

      const log = $('modLog');
      log.replaceChildren();
      const entries = data.log || [];
      if (!entries.length) log.append(el('li', 'muted', 'No activity yet.'));
      entries.forEach((e) => {
        const li = el('li');
        const mins = e.minutes
          ? ` (${e.minutes >= 1440 ? Math.round(e.minutes / 1440) + ' d' : e.minutes >= 60 ? Math.round(e.minutes / 60) + ' h' : e.minutes + ' min'})`
          : '';
        li.append(
          el('span', e.action === 'mute' ? 'no' : 'ok', e.action === 'mute' ? 'Mute: ' : 'Unmute: '),
          document.createTextNode(`${e.user_name}${mins} · ${e.by === 'website' ? 'from the website' : e.by} · ${fmtDate(e.at)}${e.reason ? ' · ' + e.reason : ''}`)
        );
        log.append(li);
      });
    },

    init() {
      $('formerForm').addEventListener('submit', async (ev) => {
        ev.preventDefault();
        const m = pickMember($('formerWho'));
        if (!m) return;
        await withBusy(ev.submitter, async () => {
          moderation.renderFormer(await api('POST', '/api/former', { user_id: m.id, reason: $('formerReason').value.trim() }));
          $('formerForm').reset();
          membersLoadedAt = 0;
          await loadMembers(true);
          toast(`${m.display_name} was removed from the guild data.`);
        });
      });
      const cleanBtn = confirmButton('Clean up now', 'btn-gold', (b) => withBusy(b, async () => {
        moderation.renderFormer(await api('POST', '/api/cleanup'));
        membersLoadedAt = 0;
        toast('Cleanup done.');
      }));
      cleanBtn.id = 'cleanupBtn';
      $('cleanupBtn').replaceWith(cleanBtn);
      $('muteForm').addEventListener('submit', async (ev) => {
        ev.preventDefault();
        const m = pickMember($('muteWho'));
        if (!m) return;
        await withBusy(ev.submitter, async () => {
          moderation.render(await api('POST', '/api/mutes', {
            user_id: m.id, minutes: Number($('muteMinutes').value), reason: $('muteReason').value.trim(),
          }));
          $('muteWho').value = ''; $('muteReason').value = '';
          toast(`${m.display_name} muted.`);
        });
      });
      // Keep the "quedan X min" countdowns fresh
      setInterval(() => {
        document.querySelectorAll('#muteList .countdown').forEach((c) => { c.textContent = fmtRemaining(c.dataset.until); });
      }, 30000);
    },
  };

  // =================================================================
  // OFFICERS: WELCOME (welcome message + nicknames)
  // =================================================================
  const welcome = {
    async load() {
      const [data] = await Promise.all([api('GET', '/api/welcome'), loadMembers(true)]);
      $('welcomeChannel').textContent = data.channel;
      $('welcomeText').value = data.welcome_message;
      welcome.preview();
      welcome.renderNoNick();
      welcome.renderJoins(data.joins || []);
    },

    preview() {
      const box = $('welcomePreview');
      box.replaceChildren();
      $('welcomeText').value.split('{user}').forEach((part, i) => {
        if (i > 0) box.append(el('span', 'mention', '@NewMember'));
        box.append(document.createTextNode(part));
      });
    },

    nickForm(m, onDone) {
      const form = el('form', 'inline-form');
      const input = el('input', 'input');
      input.maxLength = 32; input.placeholder = 'Nickname'; input.value = m.nick || '';
      input.setAttribute('aria-label', `Nickname for ${m.display_name}`);
      const save = el('button', 'btn btn-gold btn-small', 'Set');
      save.type = 'submit';
      form.append(input, save);
      form.addEventListener('submit', (ev) => {
        ev.preventDefault();
        withBusy(save, async () => {
          const nick = input.value.trim();
          await api('POST', '/api/nickname', { user_id: m.id, nick });
          m.nick = nick || null;
          m.display_name = nick || m.username;
          toast(nick ? `Nickname set: ${nick}` : 'Nickname removed.');
          onDone();
        });
      });
      return form;
    },

    renderNoNick() {
      const ul = $('noNickList');
      ul.replaceChildren();
      const list = members.filter((m) => !m.nick).sort((a, b) => a.username.localeCompare(b.username));
      if (!list.length) { emptyRow(ul, 'Everyone has a nickname.'); return; }
      list.forEach((m) => {
        const row = el('li', 'plaque row');
        row.append(person(m.display_name, '@' + m.username, m.avatar), welcome.nickForm(m, welcome.renderNoNick));
        ul.append(row);
      });
    },

    renderJoins(joins) {
      const ul = $('joinList');
      ul.replaceChildren();
      if (!joins.length) { emptyRow(ul, 'Nobody has joined since this log was switched on.'); return; }
      joins.forEach((j) => {
        const m = memberById(j.id);
        const row = el('li', 'plaque row row-2');
        const status = !j.still_here ? 'Left the server' : j.nick ? `Nickname: ${j.nick}` : 'No nickname yet';
        row.append(person(j.display_name, `Joined ${fmtDate(j.joined_at)} · ${status}`, m && m.avatar));
        row.append(m ? welcome.nickForm(m, () => welcome.load()) : el('span'));
        ul.append(row);
      });
    },

    init() {
      $('welcomeText').addEventListener('input', welcome.preview);
      $('welcomeSave').addEventListener('click', (ev) => withBusy(ev.currentTarget, async () => {
        await api('PUT', '/api/welcome', { welcome_message: $('welcomeText').value });
        toast('Welcome message saved.');
      }));
    },
  };

  // =================================================================
  // TABS
  // =================================================================
  const panels = { profile, power, classes, boss, tournament, guides, hall };
  if (IS_OFFICER) Object.assign(panels, { applications: queue, moderation, welcome });
  let current = null;

  async function show(name) {
    if (!panels[name]) name = 'profile';
    current = name;
    document.querySelectorAll('.panel').forEach((p) => { p.hidden = p.id !== `panel-${name}`; });
    document.querySelectorAll('.tab').forEach((t) => {
      const on = t.dataset.panel === name;
      t.classList.toggle('active', on);
      if (on) t.setAttribute('aria-current', 'page'); else t.removeAttribute('aria-current');
    });
    $('bannerTitle').textContent = $(`panel-${name}`).dataset.title;
    if (location.hash !== `#${name}`) history.replaceState(null, '', `#${name}`);
    window.scrollTo(0, 0);
    try { await panels[name].load(); }
    catch (e) { toast(e.message, true); }
  }

  document.querySelectorAll('.tab').forEach((t) => t.addEventListener('click', () => show(t.dataset.panel)));
  window.addEventListener('hashchange', () => show(location.hash.slice(1)));
  Object.values(panels).forEach((p) => p.init());

  // Refresh the visible panel every 30 s (but not while you're typing or reading a guide)
  setInterval(() => {
    const active = document.activeElement;
    const typing = active && ['INPUT', 'TEXTAREA', 'SELECT'].includes(active.tagName);
    const dialogOpen = $('guideDialog').open;
    if (!typing && !dialogOpen && ['applications', 'moderation', 'tournament', 'boss'].includes(current)) {
      panels[current].load().catch(() => {});
    }
  }, 30000);

  show(location.hash.slice(1));
})();

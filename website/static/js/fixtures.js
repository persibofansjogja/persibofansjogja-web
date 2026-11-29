(() => {
  const list = document.querySelector('#fixture-list');
  const status = document.querySelector('#fixture-status');
  const updated = document.querySelector('#fixture-updated');
  const refresh = document.querySelector('#refresh-fixtures');
  const initialData = document.querySelector('#fixture-data');

  if (!list || !status || !refresh) return;

  // The initial HTML already contains archived matches. No startup fetch.
  let matches = [];
  try {
    matches = initialData ? JSON.parse(initialData.textContent || '[]') : [];
    if (!Array.isArray(matches)) matches = [];
  } catch (_) {
    matches = [];
  }

  let filter = 'all';
  const esc = s => String(s ?? '').replace(/[&<>"']/g, c => ({
    '&':'&amp;', '<':'&lt;', '>':'&gt;', '"':'&quot;', "'":'&#39;'
  }[c]));

  function render() {
    const visible = matches.filter(m => filter === 'all' || m.status === filter);
    if (!visible.length) {
      list.innerHTML = '<div class="fixture-empty"><span>✳</span><h3>BELUM ADA PERTANDINGAN</h3><p>Tidak ada data untuk kategori ini.</p></div>';
      return;
    }

    list.innerHTML = visible.map(m => {
      const time = m.time || '';
      const venue = m.venue || '';
      const details = [
        time ? `<span class="fixture-detail"><span aria-hidden="true">◷</span><span><b>Kick-off</b>${esc(time)} WIB</span></span>` : '',
        venue ? `<span class="fixture-detail"><span aria-hidden="true">⌖</span><span><b>Stadion</b>${esc(venue)}</span></span>` : ''
      ].filter(Boolean).join('');
      const home = m.home || 'Tim kandang';
      const away = m.away || 'Tim tandang';
      const statusLabel = m.status || 'Info';
      const resultLabel = m.status === 'Selesai' ? 'SKOR AKHIR' : 'PERTANDINGAN';

      return `<article class="fixture-card">
        <div class="fixture-card-top">
          <div class="fixture-meta">
            <span class="fixture-date">${esc(m.date || 'Tanggal belum tersedia')}</span>
            ${m.matchweek ? `<span class="fixture-week">PEKAN ${esc(m.matchweek)}</span>` : ''}
            ${m.phase ? `<span class="fixture-phase-tag">${esc(m.phase)}</span>` : ''}
          </div>
          <span class="fixture-status-tag ${m.status === 'Selesai' ? 'done' : ''}">${esc(statusLabel)}</span>
        </div>
        <div class="fixture-matchup">
          <div class="fixture-team fixture-team-home">
            <span class="fixture-team-role">KANDANG</span>
            <strong>${esc(home)}</strong>
          </div>
          <div class="fixture-result">
            ${m.score ? `<strong class="fixture-score">${esc(m.score)}</strong>` : '<strong class="fixture-vs">VS</strong>'}
            <span class="fixture-result-label">${resultLabel}</span>
          </div>
          <div class="fixture-team fixture-team-away">
            <span class="fixture-team-role">TANDANG</span>
            <strong>${esc(away)}</strong>
          </div>
        </div>
        ${details ? `<div class="fixture-details">${details}</div>` : ''}
      </article>`;
    }).join('');
  }

  async function load() {
    status.hidden = false;
    status.textContent = 'Memperbarui arsip jadwal dan hasil pertandingan…';
    refresh.disabled = true;

    try {
      const response = await fetch('/api/jadwal-persibo', {
        headers: { 'Accept': 'application/json' }
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);

      const data = await response.json();
      if (!Array.isArray(data.matches)) throw new Error('Format data pertandingan tidak valid');

      matches = data.matches;
      filter = 'all';
      document.querySelectorAll('.fixture-filter').forEach(button => {
        button.classList.toggle('active', button.dataset.filter === 'all');
      });

      if (updated) updated.textContent = data.updated ? `Arsip diperbarui ${data.updated}` : '';
      status.hidden = matches.length > 0;
      if (!matches.length) status.textContent = data.error || 'Belum ada data pertandingan yang tersimpan.';
      render();
    } catch (_) {
      // Keep the server-rendered data visible if the refresh request fails.
      status.textContent = 'Pembaruan gagal. Data yang sedang ditampilkan tetap dipertahankan.';
      status.hidden = matches.length > 0;
    } finally {
      refresh.disabled = false;
    }
  }

  document.querySelectorAll('.fixture-filter').forEach(button => {
    button.addEventListener('click', () => {
      document.querySelectorAll('.fixture-filter').forEach(item => {
        item.classList.toggle('active', item === button);
      });
      filter = button.dataset.filter || 'all';
      render();
    });
  });

  refresh.addEventListener('click', load);
})();

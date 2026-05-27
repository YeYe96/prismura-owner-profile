/* ============================================================
   Prismura Immersive — Profile Scrollytelling
   ============================================================ */

const ProfileView = {
    profileData: null,

    async init() {
        ParticleNet.init();
        this._setupScrollObserver();
        this._bindModalEsc();
        await this._loadProfile();
        await this._loadHistory();
    },

    async _loadProfile() {
        try {
            const data = await fetch('/api/profiles/self?type=personal').then(r => {
                if (!r.ok) throw new Error('no profile');
                return r.json();
            });
            this.profileData = data;
            this._render(data.content);
        } catch (_) {
            document.getElementById('hero-name').textContent = '';
            document.getElementById('hero-meta').textContent = '还没有画像数据，点击下方按钮开始分析。';
            document.getElementById('no-profile-hint').style.display = 'block';
        }
    },

    async _loadHistory() {
        const container = document.getElementById('profile-history');
        if (!container) return;
        try {
            const data = await fetch('/api/profiles').then(r => r.json());
            this._renderHistory(data.history || []);
        } catch (_) {
            this._renderHistory([]);
        }
    },

    _renderHistory(items) {
        const container = document.getElementById('profile-history');
        if (!container) return;
        if (!items.length) {
            container.innerHTML = '<div class="history-empty">暂无历史快照</div>';
            return;
        }
        container.innerHTML = items.slice(0, 12).map(item => `
            <button class="history-card" onclick="ProfileView.openHistory('${item.name}')">
                <span class="history-card-label">快照</span>
                <span class="history-card-name">${this._escHtml(item.name)}</span>
                <span class="history-card-time">${this._formatDate(item.modified)}</span>
            </button>
        `).join('');
    },

    async openHistory(name) {
        const data = await fetch(`/api/profiles/${encodeURIComponent(name)}?type=history`).then(r => {
            if (!r.ok) throw new Error('history not found');
            return r.json();
        });
        this.profileData = data;
        this._render(data.content);
        window.scrollTo({ top: 0, behavior: 'smooth' });
    },

    _render(markdown) {
        // Try to extract structured JSON block first
        const profile = this._extractProfileJSON(markdown);
        const cleanMd = markdown.replace(/<!--\s*PRISMURA_PROFILE[\s\S]*?-->/, '').trim();
        const lines = cleanMd.split('\n');

        this._renderHero(lines, profile);

        // Axes: prefer JSON, fallback to regex
        const axes = profile ? this._axesFromJSON(profile) : this._extractAxesRegex(lines);
        if (axes.length) this._renderAxisGrid(axes);

        // Sections: if we have JSON axes, render them as carousel from JSON
        if (profile && profile.axes && profile.axes.length) {
            this._renderSectionsWithJSON(lines, profile);
        } else {
            this._renderSections(lines);
        }
        // Init carousels after DOM is ready
        requestAnimationFrame(() => this._initCarousels());
    },

    _extractProfileJSON(markdown) {
        const m = markdown.match(/<!--\s*PRISMURA_PROFILE\s*\n([\s\S]*?)\n\s*-->/);
        if (!m) return null;
        try { return JSON.parse(m[1]); } catch (_) { return null; }
    },

    _axesFromJSON(profile) {
        return (profile.axes || []).map(a => ({
            num: a.num,
            name: a.name,
            score: a.score,
            label: a.label || '',
            summary: a.summary || '',
            confidence: a.confidence,
            evidence: a.evidence || [],
            predictions: a.predictions || [],
        }));
    },

    _renderHero(lines, profile) {
        if (profile && profile.name) {
            document.getElementById('hero-name').textContent = profile.name;
            // Build meta from structured data
            const meta = profile.meta || {};
            const parts = [];
            if (meta.location) parts.push(meta.location);
            if (meta.occupation) parts.push(meta.occupation);
            if (meta.languages) parts.push(meta.languages.join(' / '));
            if (parts.length) {
                document.getElementById('hero-meta').textContent = parts.join(' · ');
            }
        } else {
            const h1 = lines.find(l => l.startsWith('# '));
            if (h1) {
                document.getElementById('hero-name').textContent = h1.replace(/^#\s+/, '').replace(/[🧠📊]/g, '').trim();
            }
            const metaLines = lines.filter(l => l.startsWith('> '));
            if (metaLines.length) {
                const meta = metaLines.map(l => l.replace(/^>\s*/, '').replace(/\*\*/g, '')).join('\n');
                document.getElementById('hero-meta').textContent = meta;
            }
        }
    },

    _extractAxesRegex(lines) {
        const axes = [];
        const axisRegex = /^###\s+轴\s*(\d+)\s*[·:：｜|]\s*(.+)/;
        const scoreRegex = /\*?\*?(?:分数|评分)[：:]\s*([\d.]+)/;
        const labelRegex = /\*?\*?标签[：:]\s*(.+?)(?:\*?\*?\s*$)/;
        let i = 0;
        while (i < lines.length) {
            const m = lines[i].match(axisRegex);
            if (m) {
                const axis = { num: parseInt(m[1]), name: m[2].trim(), score: null, label: '' };
                for (let j = i + 1; j < Math.min(i + 8, lines.length); j++) {
                    const sm = lines[j].match(scoreRegex);
                    if (sm) axis.score = parseFloat(sm[1]);
                    const lm = lines[j].match(labelRegex);
                    if (lm) axis.label = lm[1].replace(/\*\*/g, '').trim();
                }
                axes.push(axis);
            }
            i++;
        }
        return axes;
    },

    _renderAxisGrid(axes) {
        const grid = document.getElementById('axis-grid');
        grid.innerHTML = axes.map(a => `
            <div class="axis-card" data-score="${a.score || 0}">
                <div class="axis-card-header">
                    <span class="axis-card-name">轴${a.num} · ${a.name}</span>
                    <span class="axis-card-score">${a.score != null ? a.score.toFixed(2) : '—'}</span>
                </div>
                <div class="axis-card-bar">
                    <div class="axis-card-bar-fill" style="width: 0%" data-target="${(a.score || 0) * 100}"></div>
                </div>
                <div class="axis-card-label">${a.label || ''}</div>
            </div>
        `).join('');
    },

    _renderSectionsWithJSON(lines, profile) {
        const container = document.getElementById('report-sections');
        const axes = profile.axes || [];

        // Build axis carousel from JSON (deterministic, no regex needed)
        const axisCards = axes.map((a, i) => {
            const body = [
                `<p><strong>评分：</strong>${a.score} / 信心：${a.confidence}</p>`,
                a.summary ? `<p>${this._escHtml(a.summary)}</p>` : '',
                a.evidence && a.evidence.length
                    ? `<p><strong>证据：</strong>${a.evidence.map(e => this._escHtml(e)).join('、')}</p>` : '',
                a.predictions && a.predictions.length
                    ? `<p><strong>场景预测：</strong>${a.predictions.map(p => this._escHtml(p)).join('；')}</p>` : '',
            ].filter(Boolean).join('');
            return `
                <div class="hscroll-card" data-card-idx="${i}" data-track-id="axes-json">
                    <div class="hscroll-card-inner">
                        <div class="axis-section-header">
                            <span class="axis-section-num">${String(a.num).padStart(2, '0')}</span>
                            <h3>轴${a.num} · ${this._escHtml(a.name)}</h3>
                        </div>
                        <div class="axis-section-label">${this._escHtml(a.label)}</div>
                        <div class="report-body">${body}</div>
                    </div>
                </div>`;
        }).join('');

        let html = '';

        // Axis carousel from JSON
        if (axes.length) {
            html += `
                <section class="hscroll-section fade-in" id="section-axes-json">
                    <div class="hscroll-header"><h2>十二轴人格侧写</h2></div>
                    <div class="hscroll-viewport">
                        <div class="hscroll-track" data-track-id="axes-json">${axisCards}</div>
                    </div>
                    <div class="hscroll-dots" data-dots-id="axes-json">
                        ${axes.map((_, i) => `<span class="hscroll-dot${i === 0 ? ' active' : ''}"></span>`).join('')}
                    </div>
                </section>`;
        }

        // Remaining markdown sections — skip the axis section (already rendered from JSON)
        const sections = [];
        let current = null;
        const axisKeywords = ['12轴', '十二轴', '人格侧写'];
        for (const line of lines) {
            if (line.startsWith('## ')) {
                if (current) sections.push(current);
                current = { title: line.replace(/^##\s+/, ''), lines: [] };
            } else if (current) {
                current.lines.push(line);
            }
        }
        if (current) sections.push(current);

        const narrativeCarouselKeywords = ['跨轴洞察', '叙事'];
        for (let i = 0; i < sections.length; i++) {
            const s = sections[i];
            // Skip axis section — already rendered from JSON
            if (axisKeywords.some(k => s.title.includes(k))) continue;
            if (narrativeCarouselKeywords.some(k => s.title.includes(k))) {
                html += this._renderCarouselSection(s.title, s.lines, `carousel-${i}`);
            } else {
                html += `
                    <section class="report-section" data-idx="${i}">
                        <div class="section-inner fade-in">
                            <h2>${s.title}</h2>
                            <div class="report-body">${marked.parse(s.lines.join('\n'))}</div>
                        </div>
                    </section>`;
            }
        }

        // Shared modal
        html += this._modalHtml();
        container.innerHTML = html;
    },

    _renderSections(lines) {
        const container = document.getElementById('report-sections');
        const sections = [];
        let current = null;
        for (const line of lines) {
            if (line.startsWith('## ')) {
                if (current) sections.push(current);
                current = { title: line.replace(/^##\s+/, ''), lines: [] };
            } else if (current) {
                current.lines.push(line);
            }
        }
        if (current) sections.push(current);

        const carouselKeywords = ['12轴', '十二轴', '人格侧写', '跨轴洞察', '叙事'];
        let html = '';
        for (let i = 0; i < sections.length; i++) {
            const s = sections[i];
            if (carouselKeywords.some(k => s.title.includes(k))) {
                html += this._renderCarouselSection(s.title, s.lines, `carousel-${i}`);
            } else {
                html += `
                    <section class="report-section" data-idx="${i}">
                        <div class="section-inner fade-in">
                            <h2>${s.title}</h2>
                            <div class="report-body">${marked.parse(s.lines.join('\n'))}</div>
                        </div>
                    </section>`;
            }
        }
        html += this._modalHtml();
        container.innerHTML = html;
    },

    _modalHtml() {
        return `
            <div class="axis-modal-overlay" id="card-modal-overlay" onclick="if(event.target===this)ProfileView.closeCardModal()">
                <div class="axis-modal">
                    <button class="axis-modal-close" onclick="ProfileView.closeCardModal()">
                        <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5"><path d="M18 6L6 18M6 6l12 12"/></svg>
                    </button>
                    <div class="axis-modal-body" id="card-modal-body"></div>
                </div>
            </div>`;
    },

    _escHtml(s) {
        const d = document.createElement('div');
        d.textContent = s || '';
        return d.innerHTML;
    },

    _formatDate(value) {
        if (!value) return '';
        return new Date(value).toLocaleString('zh-CN', {
            month: '2-digit',
            day: '2-digit',
            hour: '2-digit',
            minute: '2-digit',
        });
    },

    _renderCarouselSection(title, lines, id) {
        const blocks = [];
        let current = null;
        for (const line of lines) {
            if (/^###\s+/.test(line)) {
                if (current) blocks.push(current);
                current = { heading: line.replace(/^###\s+/, ''), lines: [] };
            } else if (current) {
                current.lines.push(line);
            }
        }
        if (current) blocks.push(current);
        if (!blocks.length) return '';

        const cards = blocks.map((block, i) => `
            <div class="hscroll-card" data-card-idx="${i}" data-track-id="${id}">
                <div class="hscroll-card-inner">
                    <div class="axis-section-header">
                        <span class="axis-section-num">${String(i + 1).padStart(2, '0')}</span>
                        <h3>${block.heading}</h3>
                    </div>
                    <div class="report-body">${marked.parse(block.lines.join('\n'))}</div>
                </div>
            </div>
        `).join('');

        return `
            <section class="hscroll-section fade-in" id="section-${id}">
                <div class="hscroll-header">
                    <h2>${title}</h2>
                </div>
                <div class="hscroll-viewport">
                    <div class="hscroll-track" data-track-id="${id}">
                        ${cards}
                    </div>
                </div>
                <div class="hscroll-dots" data-dots-id="${id}">
                    ${blocks.map((_, i) => `<span class="hscroll-dot${i === 0 ? ' active' : ''}"></span>`).join('')}
                </div>
            </section>
        `;
    },

    // Modal (shared by all carousels)
    openCardModal(trackId, cardIdx) {
        const track = document.querySelector(`.hscroll-track[data-track-id="${trackId}"]`);
        if (!track) return;
        const cards = track.querySelectorAll('.hscroll-card:not(.hscroll-clone)');
        if (!cards[cardIdx]) return;

        const card = cards[cardIdx];
        const content = card.querySelector('.hscroll-card-inner').innerHTML;
        const overlay = document.getElementById('card-modal-overlay');
        const body = document.getElementById('card-modal-body');
        body.innerHTML = content;
        overlay.classList.add('open');
        document.body.style.overflow = 'hidden';
        this._stopAutoScroll();
    },

    closeCardModal() {
        const overlay = document.getElementById('card-modal-overlay');
        overlay.classList.remove('open');
        document.body.style.overflow = '';
        this._restartAutoScroll();
    },

    _bindModalEsc() {
        document.addEventListener('keydown', (e) => {
            if (e.key === 'Escape') this.closeCardModal();
        });
    },

    _carouselTimers: [],
    _autoScrollPaused: false,

    _startAutoScroll() {
        document.querySelectorAll('.hscroll-track').forEach(track => {
            const realCards = track.querySelectorAll('.hscroll-card');
            const trackId = track.dataset.trackId;
            let realWidth = 0;
            realCards.forEach(c => { realWidth += c.offsetWidth + 20; });

            // Clone cards for seamless loop
            realCards.forEach(c => {
                const clone = c.cloneNode(true);
                clone.classList.add('hscroll-clone');
                clone.style.cursor = 'pointer';
                clone.addEventListener('click', () => {
                    const idx = parseInt(c.dataset.cardIdx);
                    ProfileView.openCardModal(trackId, idx);
                });
                track.appendChild(clone);
            });
            track._realWidth = realWidth;

            const timer = setInterval(() => {
                if (this._autoScrollPaused) return;
                track.scrollLeft += 1;
                if (track.scrollLeft >= realWidth) {
                    track.scrollLeft -= realWidth;
                }
            }, 20);
            this._carouselTimers.push(timer);
        });
    },

    _stopAutoScroll() {
        this._autoScrollPaused = true;
    },

    _restartAutoScroll() {
        this._autoScrollPaused = false;
    },

    _initCarousels() {
        document.querySelectorAll('.hscroll-track').forEach(track => {
            const trackId = track.dataset.trackId;
            const cardCount = track.querySelectorAll('.hscroll-card').length;
            const dotsContainer = document.querySelector(`.hscroll-dots[data-dots-id="${trackId}"]`);

            track.style.scrollSnapType = 'none';

            // Update dots on scroll
            track.addEventListener('scroll', () => {
                const card = track.querySelector('.hscroll-card');
                if (!card || !dotsContainer) return;
                const cardWidth = card.offsetWidth + 20;
                const idx = Math.round(track.scrollLeft / cardWidth) % cardCount;
                dotsContainer.querySelectorAll('.hscroll-dot').forEach((dot, i) => {
                    dot.classList.toggle('active', i === idx);
                });
            });

            // Mouse drag
            let isDragging = false, startX = 0, scrollStart = 0;
            track.addEventListener('mousedown', (e) => {
                isDragging = true;
                startX = e.pageX;
                scrollStart = track.scrollLeft;
                track.style.cursor = 'grabbing';
                this._stopAutoScroll();
                e.preventDefault();
            });
            document.addEventListener('mousemove', (e) => {
                if (!isDragging) return;
                track.scrollLeft = scrollStart - (e.pageX - startX);
            });
            document.addEventListener('mouseup', () => {
                if (!isDragging) return;
                isDragging = false;
                track.style.cursor = '';
                this._restartAutoScroll();
            });

            // Click card to open modal
            track.querySelectorAll('.hscroll-card').forEach(card => {
                card.addEventListener('click', (e) => {
                    if (Math.abs(e.pageX - startX) > 5) return;
                    const idx = parseInt(card.dataset.cardIdx);
                    ProfileView.openCardModal(trackId, idx);
                });
                card.style.cursor = 'pointer';
            });

            // Prevent page scroll when scrolling inside card
            track.querySelectorAll('.hscroll-card-inner').forEach(inner => {
                inner.addEventListener('wheel', (e) => {
                    const atTop = inner.scrollTop <= 0;
                    const atBottom = inner.scrollTop + inner.clientHeight >= inner.scrollHeight - 1;
                    if ((atTop && e.deltaY < 0) || (atBottom && e.deltaY > 0)) return;
                    if (inner.scrollHeight > inner.clientHeight) {
                        e.stopPropagation();
                        e.preventDefault();
                        inner.scrollTop += e.deltaY;
                    }
                }, { passive: false });
            });
        });

        this._startAutoScroll();
    },

    _setupScrollObserver() {
        const observer = new IntersectionObserver((entries) => {
            entries.forEach(entry => {
                if (entry.isIntersecting) {
                    entry.target.classList.add('visible');
                    entry.target.querySelectorAll('.axis-card-bar-fill').forEach(bar => {
                        const target = bar.dataset.target;
                        if (target) setTimeout(() => { bar.style.width = target + '%'; }, 100);
                    });
                }
            });
        }, { threshold: 0.1, rootMargin: '0px 0px -40px 0px' });

        const mutObs = new MutationObserver(() => {
            document.querySelectorAll('.fade-in:not(.observed), .axis-card:not(.observed)').forEach(el => {
                el.classList.add('observed');
                observer.observe(el);
            });
        });
        mutObs.observe(document.body, { childList: true, subtree: true });
        document.querySelectorAll('.fade-in, .axis-card').forEach(el => {
            el.classList.add('observed');
            observer.observe(el);
        });
    },

    async reanalyze() {
        const btn = document.getElementById('btn-reanalyze');
        if (!confirm('将重新分析本机 AI 工具交互记录，生成 12 轴行为画像。\n过程通常需要 3-8 分钟，确定开始？')) return;
        btn.disabled = true;
        btn.textContent = '分析中...';
        try {
            const { task_id } = await fetch('/api/profiles/analyze', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({}),
            }).then(r => r.json());
            const poll = setInterval(async () => {
                try {
                    const s = await fetch(`/api/analysis/status/${task_id}`).then(r => r.json());
                    if (s.status === 'completed') { clearInterval(poll); location.reload(); }
                    else if (s.status === 'error') { clearInterval(poll); btn.disabled = false; btn.textContent = '重新分析'; alert('分析失败: ' + s.error); }
                } catch (_) {}
            }, 5000);
        } catch (e) { btn.disabled = false; btn.textContent = '重新分析'; alert('启动失败: ' + e.message); }
    },

    exportMarkdown() {
        if (!this.profileData) return alert('没有画像数据');
        const blob = new Blob([this.profileData.content], { type: 'text/markdown;charset=utf-8' });
        const a = document.createElement('a');
        a.href = URL.createObjectURL(blob);
        a.download = 'prismura-profile.md';
        a.click();
        URL.revokeObjectURL(a.href);
    },
};


/* ============================================================
   Particle Network — lightweight fixed viewport canvas
   ============================================================ */

const ParticleNet = {
    canvas: null,
    ctx: null,
    particles: [],
    mouse: { x: -9999, y: -9999 },
    raf: null,
    config: {
        count: 60,
        maxDist: 140,
        speed: 0.25,
        dotRadius: 1.5,
        lineColor: 'rgba(107,212,255,',
        dotColor: 'rgba(107,212,255,0.5)',
    },

    init() {
        if (this.canvas) return;  // already initialized
        if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;

        this.canvas = document.createElement('canvas');
        this.canvas.id = 'particle-net';
        document.body.prepend(this.canvas);

        this.ctx = this.canvas.getContext('2d');
        this.resize();
        this.spawn();
        this.bindEvents();
        this.loop();
    },

    resize() {
        this.canvas.width = window.innerWidth;
        this.canvas.height = window.innerHeight;
    },

    spawn() {
        this.particles = [];
        for (let i = 0; i < this.config.count; i++) {
            this.particles.push({
                x: Math.random() * this.canvas.width,
                y: Math.random() * this.canvas.height,
                vx: (Math.random() - 0.5) * this.config.speed,
                vy: (Math.random() - 0.5) * this.config.speed,
            });
        }
    },

    bindEvents() {
        window.addEventListener('resize', () => { this.resize(); this.spawn(); });
        document.addEventListener('mousemove', (e) => { this.mouse.x = e.clientX; this.mouse.y = e.clientY; });
        document.addEventListener('mouseleave', () => { this.mouse.x = -9999; this.mouse.y = -9999; });
    },

    loop() {
        const { ctx, canvas, particles, config, mouse } = this;
        ctx.clearRect(0, 0, canvas.width, canvas.height);

        for (const p of particles) {
            p.x += p.vx;
            p.y += p.vy;
            if (p.x < 0 || p.x > canvas.width) p.vx *= -1;
            if (p.y < 0 || p.y > canvas.height) p.vy *= -1;
        }

        for (let i = 0; i < particles.length; i++) {
            const a = particles[i];
            ctx.beginPath();
            ctx.arc(a.x, a.y, config.dotRadius, 0, Math.PI * 2);
            ctx.fillStyle = config.dotColor;
            ctx.fill();

            for (let j = i + 1; j < particles.length; j++) {
                const b = particles[j];
                const dx = a.x - b.x;
                const dy = a.y - b.y;
                const dist = Math.sqrt(dx * dx + dy * dy);
                if (dist < config.maxDist) {
                    ctx.beginPath();
                    ctx.moveTo(a.x, a.y);
                    ctx.lineTo(b.x, b.y);
                    ctx.strokeStyle = config.lineColor + ((1 - dist / config.maxDist) * 0.25) + ')';
                    ctx.lineWidth = 0.6;
                    ctx.stroke();
                }
            }

            // Mouse interaction
            const mdx = a.x - mouse.x;
            const mdy = a.y - mouse.y;
            const mDist = Math.sqrt(mdx * mdx + mdy * mdy);
            if (mDist < config.maxDist * 1.5) {
                ctx.beginPath();
                ctx.moveTo(a.x, a.y);
                ctx.lineTo(mouse.x, mouse.y);
                ctx.strokeStyle = config.lineColor + ((1 - mDist / (config.maxDist * 1.5)) * 0.4) + ')';
                ctx.lineWidth = 0.8;
                ctx.stroke();
            }
        }

        this.raf = requestAnimationFrame(() => this.loop());
    },
};

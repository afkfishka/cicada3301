// Browser simulation only. This module never accesses GPIO.
export function createLedPreview(parent) {
  const section = document.createElement("section");
  section.className = "led-preview";
  section.hidden = true;
  section.innerHTML = `
    <div class="led-heading"><h2>Световая индикация</h2><span>Предпросмотр · GPIO выключено</span></div>
    <div class="led-strip" aria-hidden="true"></div>
    <p class="led-status" role="status" aria-live="polite"></p>
    <label class="led-control">Проверить эффект
      <select aria-label="Режим предпросмотра ленты">
        <option value="live">События квеста</option>
        <option value="idle">Ожидание</option>
        <option value="accepted">Верный ответ</option>
        <option value="wrong">Ошибка</option>
        <option value="hint_ready">Подсказка</option>
        <option value="finished">Завершение</option>
      </select>
    </label>`;
  parent.append(section);
  const strip = section.querySelector(".led-strip");
  const pixels = Array.from({length: 40}, () => {
    const pixel = document.createElement("i");
    strip.append(pixel);
    return pixel;
  });
  const status = section.querySelector(".led-status");
  const selector = section.querySelector("select");
  const reducedMotion = matchMedia("(prefers-reduced-motion: reduce)");
  const names = {idle: "Ожидание ответа", accepted: "Верный ответ · зелёная волна",
    wrong: "Ошибка · два красных импульса", hint_ready: "Доступна подсказка",
    hint: "Подсказка открыта", finished: "Квест завершён", offline: "Связь потеряна"};
  let state = null;
  let team;
  let lastEvent;
  let effect;
  let effectStart = 0;
  let demoStart = 0;
  let offline = false;
  let frame;

  function draw(now = performance.now()) {
    frame = undefined;
    if (section.hidden) return;
    const demo = selector.value !== "live";
    const elapsed = now - (demo ? demoStart : effectStart);
    const transient = effect && elapsed < 2200;
    const mode = demo ? selector.value : offline ? "offline" : transient ? effect : state?.mode || "idle";
    const text = (demo ? "Демонстрация · " : "") + (names[mode] || names.idle);
    if (status.textContent !== text) status.textContent = text;
    const progress = demo ? 0.5 : state?.progress || 0;
    pixels.forEach((pixel, index) => {
      let color = index / pixels.length < progress ? "#90cf63" : "#25452f";
      if (mode === "offline") color = "#42453e";
      if (mode === "hint_ready" || mode === "hint") color = "#eed58a";
      if (mode === "wrong") color = reducedMotion.matches || elapsed < 500 || elapsed >= 1000 && elapsed < 1500 || demo && elapsed >= 2200 ? "#ff706a" : "#382521";
      if (mode === "accepted" || mode === "finished") {
        const head = elapsed / 1400 * (pixels.length + 10);
        color = reducedMotion.matches || mode === "finished" && elapsed >= 1400 ||
          index <= head && index > head - 10 ? "#b6ff78" : color;
      }
      pixel.style.backgroundColor = color;
    });
    if ((!demo && transient) || (demo && elapsed < 2200)) frame = requestAnimationFrame(draw);
  }
  function refresh() {
    if (frame !== undefined) cancelAnimationFrame(frame);
    draw();
  }
  selector.addEventListener("change", () => {
    demoStart = performance.now();
    effect = undefined;
    refresh();
  });
  return {
    update(next) {
      section.hidden = !next;
      offline = false;
      if (!next) {
        state = null;
        team = undefined;
        lastEvent = undefined;
        effect = undefined;
        refresh();
        return;
      }
      const newTeam = team !== next.team_id;
      const event = next.event;
      if (!newTeam && event && lastEvent !== undefined && event.id < lastEvent) return;
      if (newTeam) {
        effect = undefined;
        team = next.team_id;
      } else if (event && event.id > (lastEvent || 0)) {
        effect = event.age_ms < 4000 ? event.kind : undefined;
        effectStart = performance.now();
        if (next.mode === "finished" && effect === "accepted") effect = "finished";
      }
      lastEvent = event?.id;
      state = next;
      refresh();
    },
    disconnect() {
      offline = true;
      effect = undefined;
      refresh();
    },
  };
}

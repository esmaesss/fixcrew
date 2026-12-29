import { escape as e, inline, markdown } from "./markdown.js";

const saved = localStorage.getItem("fixcrew-language");
let lang = saved || (navigator.language.startsWith("tr") ? "tr" : "en");
const t = (tr, en) => (lang === "tr" ? tr : en);

const CREW = ["detective", "planner", "coder", "tester", "critic"];
const names = () => ({
  detective: t("Dedektif", "Detective"),
  planner: t("Planlayıcı", "Planner"),
  coder: t("Kodcu", "Coder"),
  tester: t("Testçi", "Tester"),
  critic: t("Eleştirmen", "Critic"),
  guide: t("Rehber", "Guide"),
});
const jobs = () => ({
  detective: t("Hatanın sebebini bulur ve bugün başarısız olan bir testle kanıtlar.", "Finds the cause and proves it with a test that fails today."),
  planner: t("Sebebi gideren en küçük değişikliği planlar.", "Plans the smallest change that removes the cause."),
  coder: t("Plana göre düzeltmeyi yazar; mevcut testlere dokunamaz.", "Writes the fix. It cannot touch existing tests."),
  tester: t("Yapay zekâ değil, robot: testleri internetsiz bir Docker kutusunda çalıştırır.", "Not an AI but a robot: it runs the tests in a Docker box without network."),
  critic: t("Düzeltmeyi son kez inceler, sebebi çözmüyorsa geri gönderir.", "Checks the fix one last time and sends it back if the cause remains."),
  guide: t("Repoyu okur ve sorularını satır numarası göstererek cevaplar.", "Reads the repo and answers your questions with line numbers."),
});
const outcomes = () => ({
  pull_request: [t("Düzeltme hazır", "Fix ready"), "yes"],
  draft_pull_request: [t("Kanıtlanmamış taslak", "Unproven draft"), ""],
  awaiting_plan_approval: [t("Plan onay bekliyor", "Plan needs approval"), ""],
  report: [t("Düzeltme yok, rapor var", "No fix, report only"), "no"],
});
const TOOLS = {
  way: () => "",
  read_file: (d) => t(`${d} dosyasını okuyor`, `Reading ${d}`),
  search_text: (d) => t(`Şunu arıyor: ${d}`, `Searching for ${d}`),
  search_meaning: (d) => t(`Anlamca arıyor: ${d}`, `Searching by meaning: ${d}`),
  find_symbol: (d) => t(`${d} tanımına bakıyor`, `Looking up ${d}`),
  find_uses: (d) => t(`${d} nerede kullanılıyor, izliyor`, `Following uses of ${d}`),
  list_files: () => t("Dosyalara göz atıyor", "Looking through the files"),
  list_ui: () => t("Butonları ve formları sayıyor", "Listing buttons and forms"),
  project_map: () => t("Proje haritasına bakıyor", "Checking the project map"),
};
const toolText = (name, detail) =>
  name === "way"
    ? { count: t("Dosyaları sayıyor", "Counting the files"), search: t("Arama yeterli, ilgili yeri buluyor", "A search is enough, finding the place"), expert: t("Kodu okuyarak cevaplayacak", "Reading the code to answer") }[detail]
    : (TOOLS[name] || (() => name))(detail);

function stepText(result) {
  if (lang !== "tr") return result;
  const known = {
    "bug proven": "hata kanıtlandı", "bug not proven": "hata kanıtlanamadı", "plan ready": "plan hazır",
    "new plan ready": "yeni plan hazır", "tests passed": "testler geçti", "tests failed": "testler geçmedi", "an existing test is in the way": "mevcut bir test engel oluyor",
    approved: "onayladı", rejected: "geri gönderdi", "old behaviour is broken": "eskiden çalışan bir şey bozulmuş, geri gönderdi", "service unavailable": "servise ulaşılamadı",
    "patch ready": "düzeltme yazıldı", "blocked by the rules": "kurallar engelledi",
  };
  const attempt = result.match(/^attempt (\d+): (.*)$/);
  return attempt ? `${attempt[1]}. deneme: ${known[attempt[2]] || attempt[2]}` : known[result] || result;
}

const main = document.getElementById("main");
const dialog = document.getElementById("dialog");
const picture = (name) => `<img src="/static/crew/${name}.svg" alt="" width="320" height="404">`;
const when = (seconds) => new Date(seconds * 1000).toLocaleString(lang, { dateStyle: "medium", timeStyle: "short" });

let toastTimer;
function toast(text) {
  const box = document.getElementById("toast");
  box.textContent = text;
  clearTimeout(toastTimer);
  toastTimer = setTimeout(() => (box.textContent = ""), 7000);
}

async function api(path, method = "GET", body) {
  const response = await fetch(path, {
    method,
    headers: { "X-FixCrew": "1", ...(body ? { "Content-Type": "application/json" } : {}) },
    body: body && JSON.stringify(body),
  });
  if (response.ok) return response;
  const error = await response.json().catch(() => ({}));
  throw Object.assign(new Error(error.error || t("Sunucu cevap vermedi", "The server did not answer")), error);
}
const get = async (path) => (await api(path)).json();

/** Run an action. If the user has not agreed to send code yet, ask and then try again. */
async function attempt(action) {
  try {
    return await action();
  } catch (error) {
    if (error.consent && (await askConsent())) return attempt(action);
    if (!error.consent) toast(error.message);
  }
}

function openDialog(html) {
  dialog.innerHTML = html;
  dialog.showModal();
  return new Promise((resolve) => {
    dialog.onclose = () => resolve(dialog.returnValue === "yes");
    dialog.returnValue = "";
    for (const button of dialog.querySelectorAll("[data-close]"))
      button.onclick = () => dialog.close(button.dataset.close);
  });
}

async function askConsent() {
  const yes = await openDialog(`<h2>${t("Kod parçaları modellere gönderilecek", "Parts of the code go to the models")}</h2>
    <p>${t("Rehber ve ekip, sorunla ilgili kod parçalarını NVIDIA ve Google'ın yapay zekâ servislerine gönderir. Ücretsiz planlarda bu içerik modelleri geliştirmek için kullanılabilir.", "The Guide and the crew send relevant parts of the code to AI services of NVIDIA and Google. On free plans that content may be used to improve their models.")}</p>
    <p><strong>${t("Gizli veya özel bir repoda buna izin verme.", "Do not agree for confidential code.")}</strong> ${t(".env gibi gizli dosyalar hiçbir zaman gönderilmez.", "Secret files such as .env are never sent.")}</p>
    <div class="row"><button class="main" data-close="yes">${t("Anladım, izin ver", "I understand, allow it")}</button><button data-close="no">${t("Vazgeç", "Cancel")}</button></div>`);
  if (yes) await api("/api/consent", "POST");
  return yes;
}

function codeBlock(text, first) {
  return `<pre class="code">${text.split("\n").map((line, i) => `<div><i>${first + i}</i>${e(line) || " "}</div>`).join("")}</pre>`;
}
function diffBlock(diff) {
  const kind = (line) =>
    /^(---|\+\+\+) /.test(line) ? "file" : line[0] === "+" ? "plus" : line[0] === "-" ? "minus" : "";
  return `<pre class="code">${diff.split("\n").map((line) => `<div class="${kind(line)}">${e(line) || " "}</div>`).join("")}</pre>`;
}

// Pages. Each one returns a function that is called when the user leaves it.

function scene(run) {
  const last = {};
  for (const step of run?.steps || []) last[step.agent] = step.result;
  const label = names();
  const people = CREW.map((name) => {
    let state = "";
    if (run) {
      state = run.active === name ? "active" : !last[name] ? "waiting" : /fail|reject|block|not proven|unavailable/.test(last[name]) ? "failed" : "done";
    }
    return `<li class="${state}">${picture(name)}<b>${label[name]}</b></li>`;
  });
  if (!run) people.push(`<li>${picture("guide")}<b>${label.guide}</b></li>`);
  let say = "";
  if (run?.status === "running") {
    const work = run.activity.at(-1);
    const doing = {
      detective: t("Kodu inceliyor", "Studying the code"),
      planner: t("Planı çiziyor", "Drawing the plan"),
      coder: t("Düzeltmeyi yazıyor", "Writing the fix"),
      tester: t("Testleri Docker kutusunda çalıştırıyor", "Running the tests in the Docker box"),
      critic: t("Düzeltmeyi inceliyor", "Reviewing the fix"),
    };
    const detail = work && work.agent === run.active ? toolText(work.tool, work.detail) : doing[run.active];
    say = run.active ? `${label[run.active]}: ${detail}` : run.demo ? t("Ekip hazırlanıyor", "The crew is getting ready") : t("Ekip hazırlanıyor, Docker kutusu kuruluyor", "The crew is getting ready, building the Docker box");
  } else if (run) say = outcomes()[run.outcome]?.[0] || t("Çalışma durdu", "The run stopped");
  return `<div class="scene">${say ? `<p class="say" role="status">${e(say)}</p>` : ""}<ul class="crew">${people.join("")}</ul></div>`;
}

const ideas = () => [
  t("Bu repoyu anlat", "Explain this repo"),
  t("En çok hangi dil kullanılmış?", "Which language is used most?"),
  t("Superadmin var mı?", "Is there a superadmin?"),
  t("ACID kullanıyor mu?", "Does it use ACID transactions?"),
  t("Hangi butonlar var, ne yapıyorlar?", "Which buttons exist and what do they do?"),
];
const ideaButtons = () => `<div class="ideas">${ideas().map((q) => `<button type="button" data-ask="${e(q)}">${e(q)}</button>`).join("")}</div>`;
let pendingQuestion = "";
function wireIdeas(root) {
  for (const button of root.querySelectorAll("[data-ask]"))
    button.onclick = () => {
      pendingQuestion = button.dataset.ask;
      location.hash === "#/chat" ? route() : (location.hash = "#/chat");
    };
}

async function crewPage() {
  main.innerHTML = `${scene()}
    <div class="band"><div class="wide start">
      <form id="bug"><h1>${t("Hatayı anlat, ekip kanıtlayıp düzeltsin", "Describe the bug, the crew proves and fixes it")}</h1>
        <div><label for="title">${t("Ne yanlış çalışıyor?", "What is going wrong?")}</label>
        <input id="title" maxlength="300" required placeholder="${t("Örnek: Tam 100 TL'lik sepetten kargo ücreti alınıyor", "Example: A cart of exactly 100.00 still pays for shipping")}"></div>
        <div><label for="body">${t("Ayrıntılar (isteğe bağlı)", "Details (optional)")}</label>
        <textarea id="body" placeholder="${t("Ne bekliyordun, ne oldu, hangi adımlarla?", "What did you expect, what happened, and how?")}"></textarea></div>
        <label class="check"><input type="checkbox" id="tests"> ${t("Bu sefer mevcut testleri de değiştirebilir", "This time it may change existing tests too")}</label>
        <div class="row"><button class="main">${t("Ekibi çalıştır", "Start the crew")}</button><button type="button" id="demo">${t("Demoyu izle", "Watch the demo")}</button></div>
        <p class="meta">${t("Ekip dosyalarını değiştirmez. Hazır düzeltmeyi önce sen görür, sonra iki adımda onaylarsın.", "The crew does not change your files. You see the fix first and then confirm it in two steps.")}</p>
      </form>
      <section class="guide">${picture("guide")}<div><h2>${t("Rehbere sor", "Ask the Guide")}</h2><p>${jobs().guide}</p></div><div class="full">${ideaButtons()}</div></section>
    </div>
    <div class="wide" style="margin-top:44px"><h2>${t("Kim ne yapıyor?", "Who does what?")}</h2>
      <ul class="jobs">${CREW.concat("guide").map((n) => `<li>${picture(n)}<div><h3>${names()[n]}</h3><p>${jobs()[n]}</p></div></li>`).join("")}</ul></div></div>`;
  wireIdeas(main);
  const start = (bug) =>
    attempt(async () => (location.hash = `#/runs/${(await (await api("/api/runs", "POST", bug)).json()).id}`));
  document.getElementById("bug").onsubmit = (event) => {
    event.preventDefault();
    start({ title: document.getElementById("title").value, body: document.getElementById("body").value, may_edit_tests: document.getElementById("tests").checked });
  };
  document.getElementById("demo").onclick = () => start({ demo: true });
}

async function runPage(id) {
  let timer;
  let gone = false;
  let shown = "";
  async function draw() {
    const run = await get(`/api/runs/${id}`);
    if (gone) return;
    const key = JSON.stringify([run.status, run.active, run.steps.length, run.activity.at(-1), run.commit, run.undone_by]);
    if (key !== shown) {
      shown = key;
      main.innerHTML = scene(run) + runDetails(run);
      wireRun(run, draw);
    }
    if (run.status === "running") timer = setTimeout(() => draw().catch((error) => toast(error.message)), 900);
  }
  await draw();
  return () => {
    gone = true;
    clearTimeout(timer);
  };
}

function runDetails(run) {
  const label = names();
  const found = run.investigation?.diagnosis;
  const items = (list) => `<ul>${list.map((item) => `<li>${inline(item)}</li>`).join("")}</ul>`;
  const [outcome, tone] = outcomes()[run.outcome] || [t("Çalışıyor", "Working"), ""];
  const canApply = !run.demo && run.patch && (!run.commit || run.undone_by);
  const buttons = [
    canApply && `<button class="main" data-do="apply">${t("Koda uygula…", "Apply to the code…")}</button>`,
    run.commit && !run.undone_by && `<button class="danger" data-do="undo">${t("Düzeltmeyi geri al…", "Undo the fix…")}</button>`,
    run.outcome === "awaiting_plan_approval" && `<button class="main" id="approve">${t("Planı onayla, devam et", "Approve the plan")}</button>`,
  ].filter(Boolean).join("");
  const why = run.patch?.explanation;
  return `<div class="band"><div class="wide result"><div>
    <section><div class="facts"><span class="tag ${tone}">${outcome}</span>${run.demo ? `<span class="tag">${t("Demo: yapay zekâ kullanılmadı, kod çalıştırılmadı", "Demo: no AI was used and no code was run")}</span>` : ""}${run.may_edit_tests ? `<span class="tag">${t("Mevcut testleri değiştirebilir", "May change existing tests")}</span>` : ""}${run.commit && !run.undone_by ? `<span class="tag yes">${t("Uygulandı", "Applied")}: ${e(run.commit.slice(0, 8))}</span>` : ""}${run.undone_by ? `<span class="tag">${t("Geri alındı", "Undone")}: ${e(run.undone_by.slice(0, 8))}</span>` : ""}</div>
      <h1>${e(run.issue.title)}</h1>${run.issue.body ? `<p style="white-space:pre-wrap;margin-top:10px">${e(run.issue.body)}</p>` : ""}
      ${run.reason && run.outcome === "report" ? `<p class="notice">${e(run.reason)}</p>` : ""}
      ${buttons ? `<div class="row" style="margin-top:16px">${buttons}</div>` : ""}</section>
    ${found ? `<section><h2>${t("Neden hata?", "Why is it a bug?")}</h2>${markdown(found.why_it_is_a_bug)}
      <h3>${t("Ne zaman ortaya çıkar?", "When does it appear?")}</h3>${items(found.trigger_scenarios)}
      <p>${found.evidence.map((r) => `<code>${e(r.path)}:${r.start_line}${r.end_line > r.start_line ? "-" + r.end_line : ""}</code>`).join(" ")}</p></section>`
      : run.investigation ? `<section><h2>${t("Bulgular", "Findings")}</h2>${markdown(run.investigation.notes)}</section>` : ""}
    ${run.plan && !run.patch ? `<section><h2>${t("Plan", "Plan")}</h2>${markdown(run.plan.approach)}${items(run.plan.files)}</section>` : ""}
    ${why ? `<section><h2>${t("Düzeltme", "The fix")}</h2>${markdown(why.reasoning)}
      ${why.pros.length ? `<h3>${t("Artıları", "Pros")}</h3>${items(why.pros)}` : ""}${why.cons.length ? `<h3>${t("Eksileri", "Cons")}</h3>${items(why.cons)}` : ""}</section>` : ""}
    ${run.diff ? `<section><h2>${t("Değişiklik", "The change")}</h2>${diffBlock(run.diff)}</section>` : ""}
  </div><div>
    <section><h2>${t("Adımlar", "Steps")}</h2><ol class="steps">${run.steps.map((s) => `<li>${picture(s.agent)}<div><b>${label[s.agent]}</b><br>${e(stepText(s.result))}</div><span>${s.seconds.toFixed(0)} ${t("sn", "s")}</span></li>`).join("") || ""}</ol>${run.steps.length ? "" : `<p>${t("Henüz tamamlanan adım yok", "No finished step yet")}</p>`}
      <p class="meta">${run.tokens.toLocaleString(lang)} token${run.attempts ? ` · ${run.attempts} ${t("deneme", run.attempts === 1 ? "attempt" : "attempts")}` : ""}</p></section>
    ${run.failures.length ? `<section><h3>${t("Tutmayan denemeler", "Failed attempts")}</h3>${items(run.failures)}</section>` : ""}
    ${run.fallbacks.length ? `<section><h3>${t("Yedek model kullanıldı", "Fallback models were used")}</h3>${items(run.fallbacks)}</section>` : ""}
    ${run.activity.length ? `<section><details><summary>${t("Bakılan yerler", "What was looked at")} (${run.activity.length})</summary>${items(run.activity.map((a) => `${label[a.agent]}: ${toolText(a.tool, a.detail)}`))}</details></section>` : ""}
  </div></div></div>`;
}

function wireRun(run, redraw) {
  const approve = document.getElementById("approve");
  if (approve) approve.onclick = () => attempt(async () => (await api(`/api/runs/${run.id}/approve-plan`, "POST"), redraw()));
  for (const button of main.querySelectorAll("[data-do]"))
    button.onclick = () =>
      attempt(async () => {
        const action = button.dataset.do;
        const plan = await (await api(`/api/runs/${run.id}/prepare/${action}`, "POST")).json();
        const apply = action === "apply";
        const promise = openDialog(`<h2>${apply ? t("Bu değişiklik koda yazılsın mı?", "Write this change to the code?") : t("Düzeltme geri alınsın mı?", "Undo the fix?")}</h2>
          <p>${t("Dal", "Branch")}: <code>${e(plan.branch)}</code><br>Commit: <code>${e(plan.message)}</code></p>
          <ul>${plan.files.map((f) => `<li><code>${e(f)}</code></li>`).join("")}</ul>
          <p>${apply ? t("Bu dosyalar değişecek ve tek bir commit oluşacak. GitHub'a hiçbir şey gönderilmez; istersen sonra geri alabilirsin.", "These files change and one commit is made. Nothing is pushed to GitHub, and you can undo it later.") : t("Eski hâline döndüren yeni bir commit oluşacak. Geçmiş silinmez.", "A new commit restores the old state. No history is deleted.")}</p>
          <label><input type="checkbox" id="sure"> ${apply ? t("Değişikliği okudum ve istiyorum", "I have read the change and want it") : t("Geri almak istediğimden eminim", "I am sure I want to undo it")}</label>
          <div class="row"><button class="${apply ? "main" : "danger"}" data-close="yes" id="yes" disabled>${apply ? t("Evet, uygula", "Yes, apply it") : t("Evet, geri al", "Yes, undo it")}</button><button data-close="no">${t("Vazgeç", "Cancel")}</button></div>`);
        document.getElementById("sure").onchange = (event) => (document.getElementById("yes").disabled = !event.target.checked);
        if (!(await promise)) return;
        await api("/api/confirm", "POST", { token: plan.token });
        toast(apply ? t("Düzeltme uygulandı", "The fix was applied") : t("Düzeltme geri alındı", "The fix was undone"));
        await redraw();
      });
}

async function historyPage() {
  const runs = await get("/api/runs");
  main.innerHTML = `<div class="band"><div class="wide"><h1>${t("Geçmiş", "History")}</h1>
    ${runs.length ? `<div class="table"><table><thead><tr><th>${t("Hata", "Bug")}</th><th>${t("Sonuç", "Outcome")}</th><th>${t("Tarih", "Date")}</th></tr></thead><tbody>
    ${runs.map((run) => {
      const [text, tone] = outcomes()[run.outcome] || [run.status === "running" ? t("Çalışıyor", "Working") : t("Yarıda kaldı", "Interrupted"), ""];
      const extra = run.undone_by ? t(" · geri alındı", " · undone") : run.commit ? t(" · uygulandı", " · applied") : "";
      return `<tr class="link" data-id="${run.id}"><td><a href="#/runs/${run.id}">${e(run.issue.title)}</a>${run.demo ? " (demo)" : ""}</td><td><span class="tag ${tone}">${text}</span>${extra}</td><td>${when(run.started_at)}</td></tr>`;
    }).join("")}</tbody></table></div>`
    : `<div class="empty">${picture("detective")}<h2>${t("Henüz dosya açılmadı", "No case yet")}</h2><p>${t("Ekip bir hatayla ilgilenince burada görünür.", "Runs of the crew appear here.")}</p><a class="button" href="#/">${t("Ekibe git", "Go to the crew")}</a></div>`}</div></div>`;
  for (const row of main.querySelectorAll("tr.link")) row.onclick = () => (location.hash = `#/runs/${row.dataset.id}`);
}

// Chat

function answerHtml(answer) {
  const verdict = { yes: [t("Evet", "Yes"), "yes"], no: [t("Hayır", "No"), "no"], unsure: [t("Emin değil", "Not sure"), ""] }[answer.verdict];
  const way = {
    count: t("Dosyalar sayıldı", "Files were counted"),
    search: t("Arama ile bulundu", "Found by search"),
    expert: answer.followed_code ? t("Kod okunarak çıkarıldı, çalıştırılmadı", "Worked out by reading, not run") : t("Kod okunarak cevaplandı", "Answered by reading the code"),
  }[answer.way];
  const sources = answer.sources.map((s) => `<button type="button" class="cite" data-path="${e(s.path)}" data-start="${s.start_line}" data-end="${s.end_line}">${e(s.path)}:${s.start_line}${s.end_line > s.start_line ? "-" + s.end_line : ""}</button>`);
  return `<div class="facts">${verdict ? `<span class="tag ${verdict[1]}">${verdict[0]}</span>` : ""}<span class="tag">${way}</span></div>
    ${markdown(answer.text)}
    ${answer.missing ? `<p><strong>${t("Eksik kalan", "Still open")}:</strong> ${e(answer.missing)}</p>` : ""}
    ${sources.length ? `<details><summary>${t("Kanıtlar", "Evidence")} (${sources.length})</summary>${sources.join(" ")}</details>` : ""}
    ${answer.searched.length ? `<details ${answer.verdict === "no" ? "open" : ""}><summary>${t("Nerelere bakıldı?", "Where was it searched?")} (${answer.searched.length})</summary><ul>${answer.searched.map((s) => `<li><code>${e(s)}</code></li>`).join("")}</ul></details>` : ""}
    <p class="meta">${answer.seconds} ${t("saniye", "seconds")}${answer.models.length ? " · " + e(answer.models.map((m) => m.split("/").pop()).join(", ")) : t(" · yapay zekâ kullanılmadı", " · no AI was used")}</p>`;
}

let busy = null; // The question that is being answered: { chatId, question, notes }.

async function chatPage(id = "") {
  const [chats, chat] = await Promise.all([get("/api/chats"), id ? get(`/api/chats/${id}`) : { turns: [] }]);
  main.innerHTML = `<div class="chat"><aside><a class="button" href="#/chat">${t("Yeni sohbet", "New chat")}</a>
      <ul>${chats.map((c) => `<li><a href="#/chat/${c.id}" ${c.id === id ? 'aria-current="page"' : ""} title="${e(c.title)}">${e(c.title)}</a><button class="quiet" data-delete="${c.id}" aria-label="${t("Sohbeti sil", "Delete chat")}: ${e(c.title)}">×</button></li>`).join("")}</ul></aside>
    <div class="talk"><div class="turns" id="turns"></div>
      <form id="ask"><textarea id="question" rows="1" maxlength="4000" aria-label="${t("Sorun", "Your question")}" placeholder="${t("Bu repo hakkında bir şey sor", "Ask something about this repo")}"></textarea><button class="main">${t("Sor", "Ask")}</button></form></div></div>`;
  const turns = document.getElementById("turns");
  const box = document.getElementById("question");
  const sources = new Map();
  const add = (html) => turns.insertAdjacentHTML("beforeend", html);
  const mine = (text) => add(`<div class="mine">${e(text)}</div>`);
  const remember = (answer) => {
    for (const s of answer.sources) sources.set(`${s.path}:${s.start_line}-${s.end_line}`, s);
  };
  for (const turn of chat.turns) {
    remember(turn.answer);
    mine(turn.question);
    add(`<div class="answer">${picture("guide")}<div>${answerHtml(turn.answer)}</div></div>`);
  }
  if (!chat.turns.length && !(busy && busy.chatId === id))
    add(`<div class="empty">${picture("guide")}<h1>${t("Bu repoyu birlikte gezelim", "Let us explore this repo")}</h1><p>${t("Basit soruları aramayla, zor soruları kodu okuyarak cevaplarım. Her cevapta satırı gösteririm.", "I answer simple questions by search and hard ones by reading the code. Every answer shows the lines.")}</p>${ideaButtons()}</div>`);
  wireIdeas(turns);
  turns.scrollTop = turns.scrollHeight;

  turns.onclick = (event) => {
    const button = event.target.closest(".cite");
    if (!button) return;
    const { path, start, end } = button.dataset;
    const source = sources.get(`${path}:${start}-${end}`);
    openDialog(`<h2>${e(path)}</h2>${source ? `${source.note ? `<p>${e(source.note)}</p>` : ""}${codeBlock(source.code, source.start_line)}` : `<p>${t("Bu satırlar kayıtlı değil.", "These lines were not saved.")}</p>`}<div class="row"><button data-close="no">${t("Kapat", "Close")}</button></div>`);
  };
  for (const button of main.querySelectorAll("[data-delete]"))
    button.onclick = async () => {
      const yes = await openDialog(`<h2>${t("Bu sohbet silinsin mi?", "Delete this chat?")}</h2><p>${t("Soruların ve cevapların bu bilgisayardan silinir.", "The questions and answers are deleted from this computer.")}</p><div class="row"><button class="danger" data-close="yes">${t("Sil", "Delete")}</button><button data-close="no">${t("Vazgeç", "Cancel")}</button></div>`);
      if (!yes) return;
      await attempt(() => api(`/api/chats/${button.dataset.delete}`, "DELETE"));
      button.dataset.delete === id ? (location.hash = "#/chat") : route();
    };

  let left = false;
  async function ask(question) {
    if (busy) return toast(t("Rehber şu an başka bir soruyu cevaplıyor", "The Guide is still answering another question"));
    busy = { chatId: id, question };
    turns.querySelector(".empty")?.remove();
    mine(question);
    add(`<div class="answer" id="now">${picture("guide")}<ul class="working" role="status"><li>${t("Soruyu okuyor", "Reading the question")}</li></ul></div>`);
    const now = document.getElementById("now");
    now.scrollIntoView({ block: "end" });
    try {
      const response = await api("/api/ask", "POST", { question, chat_id: id || null });
      const reader = response.body.pipeThrough(new TextDecoderStream()).getReader();
      let rest = "";
      for (;;) {
        const { value, done } = await reader.read();
        if (done) break;
        const lines = (rest + value).split("\n");
        rest = lines.pop();
        for (const line of lines) {
          const event = JSON.parse(line);
          if (event.error) throw new Error(event.error);
          if (event.progress) {
            const text = toolText(event.progress, event.detail);
            const steps = now.querySelector(".working");
            if (text) steps.insertAdjacentHTML("beforeend", `<li>${e(text)}</li>`);
            while (steps.children.length > 6) steps.firstChild.remove();
            now.scrollIntoView({ block: "end" });
          }
          if (event.answer) {
            busy = null;
            remember(event.answer);
            now.querySelector(".working").outerHTML = `<div>${answerHtml(event.answer)}</div>`;
            now.removeAttribute("id");
            now.previousElementSibling.scrollIntoView({ block: "start" });
            if (!id && !left) location.hash = `#/chat/${event.chat_id}`;
          }
        }
      }
    } catch (error) {
      busy = null;
      now.previousElementSibling.remove();
      now.remove();
      if (!left) box.value = question;
      if (error.consent) {
        if (await askConsent()) return ask(question);
      } else toast(error.message);
    } finally {
      busy = null;
    }
  }
  document.getElementById("ask").onsubmit = (event) => {
    event.preventDefault();
    const question = box.value.trim();
    if (!question) return;
    box.value = "";
    ask(question);
  };
  box.onkeydown = (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      document.getElementById("ask").requestSubmit();
    }
  };
  if (pendingQuestion) {
    const question = pendingQuestion;
    pendingQuestion = "";
    ask(question);
  }
  return () => (left = true);
}

async function settingsPage() {
  const status = await get("/api/status");
  const total = status.languages.reduce((sum, item) => sum + item.lines, 0) || 1;
  const roles = { ...names(), chat: t("Rehber, basit sorular", "Guide, simple questions"), expert: t("Rehber, zor sorular", "Guide, hard questions") };
  main.innerHTML = `<div class="band"><div class="wide"><h1>${t("Durum ve ayarlar", "Status and settings")}</h1><div class="settings" style="margin-top:26px">
    <section><h2>${t("Diller", "Languages")}</h2><div class="table"><table><tbody>${status.languages.slice(0, 8).map((l) => `<tr><td>${e(l.name)}</td><td style="width:50%"><div class="bar" style="width:${Math.max(1, (100 * l.lines) / total)}%"></div></td><td>${l.lines.toLocaleString(lang)}</td></tr>`).join("")}</tbody></table></div>
      <h2 style="margin-top:28px">${t("Anahtarlar", "Keys")}</h2>${Object.entries(status.keys).map(([name, ok]) => `<p>${{ nvidia: "NVIDIA", gemini: "Gemini" }[name]}: <span class="${ok ? "ok" : "bad"}">${ok ? t("tanımlı", "set") : t("yok, .env dosyasına ekle", "missing, add it to .env")}</span></p>`).join("")}
      <p>${t("Anlam araması", "Search by meaning")}: ${e(status.semantic)}</p>
      <h2 style="margin-top:28px">${t("Dil", "Language")}</h2><label for="language">${t("Panel dili", "Dashboard language")}</label><select id="language"><option value="tr">Türkçe</option><option value="en">English</option></select></section>
    <section><h2>${t("Modeller", "Models")}</h2><p>${t("İlk çalışan model kullanılır, sıradakiler yedektir.", "The first model that works is used. The others are fallbacks.")}</p>${Object.entries(status.models).map(([role, list]) => `<h3 style="margin-top:14px">${roles[role]}</h3><ol>${list.map((m) => `<li><code>${e(m.name.split("/").pop())}</code>${m.problem ? ` <span class="bad" title="${e(m.problem)}">${t("şu an cevap vermiyor", "not answering now")}</span>` : ""}</li>`).join("")}</ol>`).join("")}</section>
    <section><h2>${t("Kurallar", "Rules")}</h2><p>${t("Bu değerler repodaki .fixcrew.yml dosyasından gelir. İki adımlı onay kapatılamaz.", "These values come from .fixcrew.yml in the repo. The two-step confirmation cannot be switched off.")}</p><div class="table"><table><tbody>${Object.entries(status.settings).map(([k, v]) => `<tr><td><code>${e(k)}</code></td><td>${e(Array.isArray(v) ? v.join(", ") || "–" : typeof v === "object" ? Object.entries(v).map(([a, b]) => `${a}: ${b.join(", ")}`).join("; ") || "–" : v)}</td></tr>`).join("")}</tbody></table></div></section></div></div></div>`;
  const select = document.getElementById("language");
  select.value = lang;
  select.onchange = () => {
    lang = select.value;
    localStorage.setItem("fixcrew-language", lang);
    route();
  };
}

let leave = null;
let visit = 0;
async function route() {
  const [, page = "", id] = location.hash.split("/");
  const mine = ++visit;
  leave?.();
  leave = null;
  document.documentElement.lang = lang;
  const links = [["", t("Ekip", "Crew")], ["chat", t("Rehbere sor", "Ask the Guide")], ["history", t("Geçmiş", "History")], ["settings", t("Ayarlar", "Settings")]];
  const current = page === "runs" ? "history" : page;
  document.getElementById("nav").innerHTML = links.map(([key, text]) => `<a href="#/${key}" ${key === current ? 'aria-current="page"' : ""}>${text}</a>`).join("");
  try {
    const done = await ({ "": crewPage, runs: runPage, chat: chatPage, history: historyPage, settings: settingsPage }[page] || crewPage)(id);
    if (mine === visit) leave = done;
    else done?.();
  } catch (error) {
    main.innerHTML = `<div class="band empty">${picture("detective")}<h1>${t("Burada iz yok", "The trail ends here")}</h1><p>${e(error.message)}</p><a class="button" href="#/">${t("Ekibe dön", "Back to the crew")}</a></div>`;
  }
}

addEventListener("hashchange", () => {
  if (dialog.open) dialog.close("no");
  route();
});
await route();
get("/api/status").then((s) => (document.getElementById("repo").textContent = s.branch ? `${s.repo} · ${s.branch}` : s.repo)).catch(() => {});

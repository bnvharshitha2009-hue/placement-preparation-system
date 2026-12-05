/**
 * static/ai_assistant.js
 * Client-side controller for the Nova AI Interviewer live video-call stage.
 */
(function () {
  const stage = document.getElementById("ai-video-stage");
  if (!stage) return;

  const sessionId = stage.dataset.sessionId;
  const durationMinutes = parseInt(stage.dataset.durationMinutes || "20", 10);
  const isCompleted = stage.dataset.sessionStatus === "completed";

  const timerEl = document.getElementById("interview-timer");
  const novaRing = document.getElementById("nova-stage-ring");
  const novaStatusEl = document.getElementById("nova-status-text");
  const questionTopicEl = document.getElementById("nova-question-topic");
  const questionTextEl = document.getElementById("nova-question-text");
  const userTranscriptEl = document.getElementById("user-latest-transcript");
  const transcriptBar = document.getElementById("ai-transcript-bar");
  const answerInput = document.getElementById("interview-answer-input");
  const sendBtn = document.getElementById("send-answer-btn");
  const micBtn = document.getElementById("toggle-mic-btn");
  const captionsBtn = document.getElementById("toggle-captions-btn");
  const notesBtn = document.getElementById("toggle-notes-btn");
  const notesDrawer = document.getElementById("interview-notes-drawer");
  const notesList = document.getElementById("interview-transcript-history");
  const leaveBtn = document.getElementById("leave-interview-btn");
  const webcamVideo = document.getElementById("user-webcam-preview");
  const webcamFallback = document.getElementById("user-pip-fallback");

  let elapsedSeconds = 0;
  let captionsEnabled = true;
  let micActive = false;
  let recognition = null;

  function formatMMSS(totalSec) {
    const mins = Math.floor(totalSec / 60);
    const secs = totalSec % 60;
    return String(mins).padStart(2, "0") + ":" + String(secs).padStart(2, "0");
  }

  function updateTimer() {
    if (!timerEl) return;
    timerEl.textContent = formatMMSS(elapsedSeconds) + " / " + formatMMSS(durationMinutes * 60);
  }

  if (!isCompleted) {
    updateTimer();
    setInterval(function () {
      elapsedSeconds += 1;
      updateTimer();
    }, 1000);
  }

  // Optional webcam PIP
  if (!isCompleted && navigator.mediaDevices && navigator.mediaDevices.getUserMedia && webcamVideo) {
    navigator.mediaDevices
      .getUserMedia({ video: true, audio: false })
      .then(function (stream) {
        webcamVideo.srcObject = stream;
        webcamVideo.classList.remove("d-none");
        if (webcamFallback) webcamFallback.classList.add("d-none");
      })
      .catch(function () {
        // Keep clean avatar fallback if camera permission is declined or unavailable
      });
  }

  function speakText(text) {
    if (!("speechSynthesis" in window) || !text) {
      if (novaRing) novaRing.classList.remove("is-speaking");
      if (novaStatusEl) novaStatusEl.textContent = "Draco is listening...";
      return;
    }
    try {
      window.speechSynthesis.cancel();
      const utter = new SpeechSynthesisUtterance(text);
      utter.rate = 1.0;
      if (novaRing) novaRing.classList.add("is-speaking");
      if (novaStatusEl) novaStatusEl.textContent = "Draco is speaking";
      const finishSpeaking = function () {
        if (novaRing) novaRing.classList.remove("is-speaking");
        if (novaStatusEl) novaStatusEl.textContent = "Draco is listening...";
      };
      utter.onend = finishSpeaking;
      utter.onerror = finishSpeaking;
      window.speechSynthesis.speak(utter);
    } catch (_err) {
      if (novaRing) novaRing.classList.remove("is-speaking");
      if (novaStatusEl) novaStatusEl.textContent = "Draco is listening...";
    }
  }

  function escapeHtml(str) {
    return String(str)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;");
  }

  function renderHighlighted(text, phrase) {
    const safeText = escapeHtml(text);
    if (!phrase) return safeText;
    const safePhrase = escapeHtml(phrase);
    const idx = safeText.toLowerCase().indexOf(safePhrase.toLowerCase());
    if (idx === -1) return safeText;
    const before = safeText.slice(0, idx);
    const match = safeText.slice(idx, idx + safePhrase.length);
    const after = safeText.slice(idx + safePhrase.length);
    return before + '<span class="ai-phrase-highlight">' + match + "</span>" + after;
  }

  // Captions toggle
  if (captionsBtn && transcriptBar) {
    captionsBtn.addEventListener("click", function () {
      captionsEnabled = !captionsEnabled;
      captionsBtn.classList.toggle("is-active", captionsEnabled);
      transcriptBar.classList.toggle("d-none", !captionsEnabled);
    });
  }

  // Notes / transcript history drawer toggle
  if (notesBtn && notesDrawer) {
    notesBtn.addEventListener("click", function () {
      const hidden = notesDrawer.classList.toggle("d-none");
      notesBtn.classList.toggle("is-active", !hidden);
    });
  }

  // Mic toggle using Web Speech API if available
  const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;
  if (micBtn) {
    micBtn.addEventListener("click", function () {
      if (!SpeechRec) {
        if (answerInput) answerInput.focus();
        if (novaStatusEl) novaStatusEl.textContent = "Type your answer below (voice unsupported in this browser)";
        return;
      }
      if (!micActive) {
        recognition = new SpeechRec();
        recognition.lang = "en-US";
        recognition.interimResults = true;
        recognition.continuous = true;
        recognition.onresult = function (event) {
          let transcript = "";
          for (let i = 0; i < event.results.length; i++) {
            transcript += event.results[i][0].transcript + " ";
          }
          if (answerInput) answerInput.value = transcript.trim();
        };
        recognition.onend = function () {
          micActive = false;
          micBtn.classList.remove("is-active");
        };
        recognition.start();
        micActive = true;
        micBtn.classList.add("is-active");
        if (novaStatusEl) novaStatusEl.textContent = "Draco is listening...";
      } else if (recognition) {
        recognition.stop();
        micActive = false;
        micBtn.classList.remove("is-active");
      }
    });
  }

  // Submit answer to backend turn API
  async function submitAnswer() {
    if (!answerInput || !sendBtn) return;
    const answer = answerInput.value.trim();
    if (!answer) return;

    sendBtn.disabled = true;
    if (novaStatusEl) novaStatusEl.textContent = "Draco is thinking...";

    try {
      const resp = await fetch("/ai-assistant/session/" + sessionId + "/turn", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ answer: answer, elapsed_seconds: elapsedSeconds }),
      });
      if (!resp.ok) throw new Error("Turn failed");
      const data = await resp.json();

      if (userTranscriptEl) {
        userTranscriptEl.innerHTML = renderHighlighted(answer, data.highlighted_phrase);
      }
      if (questionTopicEl && data.topic_label) {
        questionTopicEl.textContent = data.topic_label;
      }
      if (questionTextEl && data.nova_reply) {
        questionTextEl.innerHTML = renderHighlighted(data.nova_reply, data.highlighted_phrase);
      }
      if (notesList) {
        notesList.insertAdjacentHTML(
          "beforeend",
          '<div class="mb-2"><strong class="text-info">You:</strong> ' +
            escapeHtml(answer) +
            '</div><div class="mb-2"><strong class="text-warning">Draco:</strong> ' +
            escapeHtml(data.nova_reply || "") +
            "</div>"
        );
      }
      answerInput.value = "";
      speakText(data.nova_reply);
    } catch (_err) {
      if (novaStatusEl) novaStatusEl.textContent = "Could not send answer. Please try again.";
    } finally {
      sendBtn.disabled = false;
    }
  }

  if (sendBtn) {
    sendBtn.addEventListener("click", submitAnswer);
  }
  if (answerInput) {
    answerInput.addEventListener("keydown", function (e) {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        submitAnswer();
      }
    });
  }

  // Leave interview -> finish & generate diagnostic report
  if (leaveBtn) {
    leaveBtn.addEventListener("click", function () {
      const form = document.getElementById("leave-interview-form");
      if (form) form.submit();
    });
  }
})();

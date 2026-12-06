const config = JSON.parse(
  document.getElementById("firebase-config").textContent,
);
const requireStaff = JSON.parse(
  document.getElementById("require-staff").textContent,
);
const status = document.getElementById("auth-status");
const error = document.getElementById("auth-error");
const submit = document.getElementById("signin-submit");
const password = document.getElementById("password");
const showError = (message) => {
  error.textContent = message;
  error.hidden = false;
};
const clearError = () => {
  error.textContent = "";
  error.hidden = true;
};
const humanError = (err) => {
  const code = err && err.code;
  if (
    [
      "auth/invalid-credential",
      "auth/wrong-password",
      "auth/user-not-found",
    ].includes(code)
  )
    return "That email or password doesn't look right. Please try again.";
  if (code === "auth/too-many-requests")
    return "Too many attempts. Please wait a moment before trying again.";
  if (code === "auth/network-request-failed")
    return "Couldn't connect. Check your connection and try again.";
  return err instanceof Error
    ? err.message
    : "Couldn't sign in. Please try again.";
};
async function start() {
  if (!window.sfs)
    await new Promise((resolve) =>
      document.addEventListener("sfs-ui-ready", resolve, { once: true }),
    );
  const [{ initializeApp }, sdk] = await Promise.all([
    import("https://www.gstatic.com/firebasejs/11.6.0/firebase-app.js"),
    import("https://www.gstatic.com/firebasejs/11.6.0/firebase-auth.js"),
  ]);
  const app = initializeApp({
    apiKey: config.apiKey,
    authDomain: config.authDomain,
    projectId: config.projectId,
  });
  const auth = sdk.getAuth(app);
  if (config.emulatorAuthUrl)
    sdk.connectAuthEmulator(auth, config.emulatorAuthUrl, {
      disableWarnings: true,
    });
  window.sfs.getToken = async () =>
    auth.currentUser ? auth.currentUser.getIdToken() : "";
  let authVersion = 0;
  sdk.onAuthStateChanged(auth, async (user) => {
    const version = ++authVersion;
    clearError();
    window.__sfsToken = "";
    window.sfs.setSession(null);
    if (!user) {
      status.textContent = "Not signed in";
      return;
    }
    status.textContent = "Checking your account…";
    try {
      const token = await user.getIdToken();
      const response = await fetch("/api/me", {
        headers: { Authorization: `Bearer ${token}` },
      });
      const me = await response.json().catch(() => ({}));
      if (version !== authVersion) return;
      if (!response.ok)
        throw new Error(me.detail || "Could not verify your session.");
      if (requireStaff && !me.is_staff)
        throw new Error(
          "This workspace is for support staff. Use Help & support in StudyForge for your own tickets.",
        );
      window.__sfsToken = token;
      window.sfs.setSession(me);
      password.value = "";
      status.textContent = `Signed in as ${me.email}${me.is_staff ? " (staff)" : ""}`;
      document.dispatchEvent(new CustomEvent("sfs-ready", { detail: me }));
    } catch (err) {
      if (version !== authVersion) return;
      window.sfs.setSession(null);
      status.textContent = "Could not open your workspace";
      showError(humanError(err));
      window.sfs.openAuth();
    }
  });
  document
    .getElementById("signin-form")
    .addEventListener("submit", async (event) => {
      event.preventDefault();
      clearError();
      submit.disabled = true;
      submit.textContent = "Signing in…";
      try {
        await sdk.signInWithEmailAndPassword(
          auth,
          document.getElementById("email").value.trim(),
          password.value,
        );
      } catch (err) {
        showError(humanError(err));
      } finally {
        submit.disabled = false;
        submit.textContent = "Sign in";
      }
    });
  document.getElementById("signout").addEventListener("click", async () => {
    try {
      await sdk.signOut(auth);
    } catch (err) {
      showError(humanError(err));
      window.sfs.openAuth();
    }
  });
}
start().catch(() => {
  window.__sfsToken = "";
  if (window.sfs) window.sfs.setSession(null);
  status.textContent = "Sign-in is unavailable";
  submit.disabled = true;
  showError(
    "Couldn't load sign-in. Check your connection and reload the page.",
  );
});

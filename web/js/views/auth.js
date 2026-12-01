// Log in, sign up, confirm email, reset password.
import { h, field, input, select, checkbox, errorArea, onSubmit, actionButton, toast } from '../dom.js';
import { get, post } from '../api.js';
import { ticket } from '../components.js';
import { STATES, today, isoDate } from '../format.js';

const PASSWORD_HINT = 'At least 10 characters. Avoid common passwords and your email address.';

function hero() {
  const valid = today(); valid.setFullYear(valid.getFullYear() + 4);
  const soon = today(); soon.setDate(soon.getDate() + 41);
  return h('section', { class: 'auth-hero' },
    h('h1', {}, 'Your tickets, matched to real jobs.'),
    h('p', { class: 'lede' },
      'Mining Match checks your licences against what each job needs. Employers see who can start. ',
      'You see what you qualify for, and your name and number stay hidden until you say yes.'),
    h('div', { class: 'tickets', 'aria-hidden': 'true' },
      ticket({ name: 'Standard 11', expiry: isoDate(valid) }),
      ticket({ name: 'Coal Board Medical', expiry: isoDate(soon) })));
}

export async function login(ctx) {
  const email = input({ type: 'email', autocomplete: 'email', required: true, name: 'email' });
  const password = input({ type: 'password', autocomplete: 'current-password', required: true, name: 'password' });
  const error = errorArea();
  const resend = h('p', { class: 'small' });
  const form = onSubmit(h('form', { class: 'stack' },
    field('Email', email), field('Password', password), error.el, resend,
    h('button', { type: 'submit', class: 'btn primary' }, 'Log in')), error, async () => {
    resend.replaceChildren();
    let started;
    try {
      started = await post('/auth/login', { email: email.value, password: password.value, use_cookie: true });
    } catch (err) {
      if (err.status === 403 && /confirm/i.test(err.message)) {
        resend.replaceChildren(h('a', { href: `#/check-email?email=${encodeURIComponent(email.value)}` }, 'Send a new confirmation link'));
      }
      throw err;
    }
    if (started && started.two_factor) {  // admins: a code from their authenticator app as well
      panel.replaceChildren(...(started.two_factor === 'setup'
        ? await twoFactorSetup(ctx, started.challenge, panel) : twoFactorCode(ctx, started.challenge)));
      panel.querySelector('h2').focus();
      return;
    }
    await ctx.refresh();
    ctx.go(ctx.home());
  });
  const panel = h('section', { class: 'panel stack', 'aria-labelledby': 'login-title' },
    h('h2', { id: 'login-title', tabindex: '-1' }, 'Log in'), form,
    h('p', { class: 'small' }, h('a', { href: '#/forgot-password' }, 'Forgot your password?')),
    h('p', { class: 'small' }, 'New to Mining Match? ', h('a', { href: '#/signup' }, 'Create an account')));
  return h('div', { class: 'auth' }, hero(), panel);
}

function codeInput() {
  return input({ inputmode: 'numeric', autocomplete: 'one-time-code', required: true, maxlength: '20', class: 'code-input' });
}

// Second step of an admin login: a code from the app, or a recovery code.
function twoFactorCode(ctx, challenge) {
  const code = codeInput();
  const error = errorArea();
  const form = onSubmit(h('form', { class: 'stack' },
    field('Code', code, 'The 6-digit code for Mining Match in your authenticator app. Lost your phone? Enter a recovery code instead.'),
    error.el, h('button', { type: 'submit', class: 'btn primary' }, 'Continue')), error, async () => {
    const session = await post('/auth/login/two-factor', { challenge, code: code.value, use_cookie: true });
    if (session.used_recovery_code) {
      toast(`Recovery code used. ${session.recovery_codes_left} left: make new ones from your account page.`);
    }
    await ctx.refresh();
    ctx.go(ctx.home());
  });
  return [h('h2', { id: 'login-title', tabindex: '-1' }, 'Enter your code'), form,
    h('p', { class: 'small' }, h('a', { href: '#/login', onclick: (event) => { event.preventDefault(); ctx.reload('h2'); } }, 'Start again'))];
}

// First admin login: set up the authenticator app, then save the recovery codes.
async function twoFactorSetup(ctx, challenge, panel) {
  const info = await post('/auth/two-factor/setup', { challenge });
  const code = codeInput();
  const error = errorArea();
  const qr = info.qr_svg
    ? h('img', { class: 'qr', src: `data:image/svg+xml;charset=utf-8,${encodeURIComponent(info.qr_svg)}`,
      alt: 'QR code for adding Mining Match to your authenticator app', width: '200', height: '200' })
    : null;
  const form = onSubmit(h('form', { class: 'stack' },
    field('Code from the app', code, 'After adding Mining Match, enter the 6-digit code the app shows.'),
    error.el, h('button', { type: 'submit', class: 'btn primary' }, 'Turn on two-factor login')), error, async () => {
    const session = await post('/auth/two-factor/setup/confirm', { challenge, code: code.value, use_cookie: true });
    panel.replaceChildren(...recoveryCodesView(session.recovery_codes, 'Save your recovery codes', async () => {
      await ctx.refresh();
      ctx.go(ctx.home());
    }, 'login-title'));
    panel.querySelector('h2').focus();
  });
  return [h('h2', { id: 'login-title', tabindex: '-1' }, 'Set up two-factor login'),
    h('p', {}, 'Admin accounts need a code from an authenticator app (such as Google Authenticator or Microsoft Authenticator) as well as the password.'),
    h('ol', { class: 'steps' },
      h('li', {}, 'In the app, add an account and scan this code.', qr),
      h('li', {}, 'Can’t scan it? Enter this key instead: ', h('code', { class: 'secret' }, info.secret),
        ' or ', h('a', { href: info.otpauth_uri }, 'open it in the app on this phone'), '.')),
    form];
}

// Shown once: after setup, and when making new codes from the account page. headingId: the id the section
// around it points at with aria-labelledby, which this heading replaces (else the section loses its name).
export function recoveryCodesView(codes, title, onDone, headingId) {
  const save = () => {
    const blob = new Blob([`Mining Match recovery codes\n\n${codes.join('\n')}\n\nEach code works once.\n`], { type: 'text/plain' });
    const url = URL.createObjectURL(blob);
    const link = h('a', { href: url, download: 'mining-match-recovery-codes.txt' });
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  return [h('h2', { id: headingId, tabindex: '-1' }, title),
    h('p', {}, 'If you lose your phone, each of these codes lets you log in once instead of an app code. Keep them somewhere safe, such as a password manager. They won’t be shown again.'),
    h('ul', { class: 'recovery-codes', 'aria-label': 'Recovery codes' }, codes.map((c) => h('li', {}, h('code', {}, c)))),
    h('div', { class: 'actions' },
      h('button', { type: 'button', class: 'btn', onclick: save }, 'Download codes'),
      actionButton('I’ve saved them, continue', onDone, { class: 'btn primary' }))];
}

export async function signup(ctx) {
  let role = ctx.query.role === 'employer' ? 'employer' : 'candidate';
  const email = input({ type: 'email', autocomplete: 'email', required: true });
  const password = input({ type: 'password', autocomplete: 'new-password', required: true, minlength: '10' });
  const name = input({ autocomplete: 'name', required: true });
  const company = input({ autocomplete: 'organization', required: true });
  const contact = input({ autocomplete: 'name' });
  const phone = input({ type: 'tel', autocomplete: 'tel' });
  const state = select(STATES, '');
  const { version: termsVersion } = await get('/terms/candidate');
  const agree = termsAgreement();
  const roleFields = h('div', { class: 'stack' });
  const drawRole = () => {
    roleFields.replaceChildren(...(role === 'candidate'
      ? [field('Full name', name), field('State you live in', state, 'Used to match you with jobs in your state.'),
        field('Mobile number (optional)', phone, 'Only shared with employers you approve.')]
      : [field('Company name', company), field('Your name (optional)', contact),
        field('Phone (optional)', phone), field('State', state)]));
    name.required = role === 'candidate';
    company.required = role === 'employer';
    agree.box.required = role === 'candidate';
    agreeSlot.replaceChildren(role === 'candidate' ? agree.el
      : h('p', { class: 'small muted' }, 'Before you can see a candidate’s name and contact details, you’ll be asked to accept our placement terms.'));
  };
  const agreeSlot = h('div', {});
  const option = (value, label) => h('label', { class: 'choice' },
    h('input', { type: 'radio', name: 'role', value, checked: role === value, onchange: () => { role = value; drawRole(); } }), label);
  drawRole();

  const error = errorArea();
  const form = onSubmit(h('form', { class: 'stack' },
    h('fieldset', { class: 'choices' }, h('legend', { class: 'visually-hidden' }, 'Account type'),
      option('candidate', 'I’m looking for work'), option('employer', 'I’m hiring')),
    roleFields, field('Email', email), field('Password', password, PASSWORD_HINT), agreeSlot,
    error.el, h('button', { type: 'submit', class: 'btn primary' }, 'Create account')), error, async () => {
    const body = { email: email.value, password: password.value };
    if (role === 'candidate') Object.assign(body, { name: name.value, location: state.value || null, phone: phone.value || null,
      accept_terms_version: termsVersion });
    else Object.assign(body, { company_name: company.value, contact_name: contact.value || null, phone: phone.value || null, location: state.value || null });
    await post(`/auth/register/${role}`, body);
    ctx.go(`/check-email?email=${encodeURIComponent(email.value)}`);
  });
  return h('div', { class: 'auth' },
    h('section', { class: 'auth-hero' }, h('h1', {}, 'Create your account'),
      h('p', { class: 'lede' }, 'Candidates join free. Employers pay only when they hire someone they found here.')),
    h('section', { class: 'panel stack' }, form,
      h('p', { class: 'small muted' }, 'We look after your details as our ',
        h('a', { href: '/privacy', target: '_blank', rel: 'noopener' }, 'privacy policy'),
        ' explains. Employers only get a candidate’s name and contact details after the candidate agrees.'),
      h('p', { class: 'small' }, 'Already have an account? ', h('a', { href: '#/login' }, 'Log in'))));
}

/** The "I agree to the candidate terms" tick box. The terms open in a new tab so nothing typed is lost. */
function termsAgreement() {
  const agree = checkbox('', false);
  agree.el.lastChild.replaceChildren('I agree to the ',
    h('a', { href: '/terms', target: '_blank', rel: 'noopener' }, 'candidate terms'));
  return agree;
}

/** Candidates who haven't agreed to the current terms (signed up earlier, or the terms changed) see this first. */
export async function acceptTerms(ctx) {
  const { version } = await get('/terms/candidate');
  const agree = termsAgreement();
  agree.box.required = true;
  const error = errorArea();
  const form = onSubmit(h('form', { class: 'stack' }, agree.el, error.el,
    h('button', { type: 'submit', class: 'btn primary' }, 'Agree and continue')), error, async () => {
    await post('/terms/candidate/accept', { version });
    await ctx.refresh();
    ctx.go(ctx.home());
  });
  return h('div', { class: 'stack narrow' },
    h('h1', {}, 'Our candidate terms'),
    h('p', { class: 'lede' }, 'Please read and agree to our candidate terms to keep using Mining Match. '
      + 'They explain that the service is free for you, how matching works and when employers see your details.'),
    h('p', {}, h('a', { href: '/terms', target: '_blank', rel: 'noopener' }, 'Read the candidate terms'), ' (opens in a new tab).'),
    h('section', { class: 'panel stack' }, form),
    h('p', { class: 'small muted' }, 'Don’t want to agree? You can ',
      h('a', { href: '#/account' }, 'download your data or delete your account'), ' instead.'));
}

export async function checkEmail(ctx) {
  const email = ctx.query.email || '';
  const address = input({ type: 'email', value: email, autocomplete: 'email' });
  return h('div', { class: 'stack' },
    h('h1', {}, 'Check your email'),
    h('p', { class: 'lede' }, email
      ? `A confirmation link is on its way to ${email}. Open it to finish setting up your account.`
      : 'Open the confirmation link we emailed you to finish setting up your account.'),
    h('p', {}, 'The link works for 48 hours. If it hasn’t arrived in a few minutes, check your junk folder or send a new one.'),
    h('div', { class: 'panel stack' }, field('Email', address),
      h('div', { class: 'actions' }, actionButton('Send a new link', async () => {
        await post('/auth/verify-email/resend', { email: address.value });
        toast('Sent. Check your inbox.');
      }))),
    h('p', {}, h('a', { href: '#/login' }, 'Back to log in')));
}

export async function verifyEmail(ctx) {
  const token = ctx.query.token;
  ctx.replace('/verify-email'); // keep the token out of the address bar and history
  try {
    if (!token) throw new Error('This link is incomplete. Open the link from your email again.');
    await post('/auth/verify-email', { token });
    return h('div', { class: 'stack' }, h('h1', {}, 'Email confirmed'),
      h('p', { class: 'lede' }, 'Your account is ready.'),
      h('p', {}, h('a', { class: 'btn primary', href: ctx.me ? `#${ctx.home()}` : '#/login' }, ctx.me ? 'Continue' : 'Log in')));
  } catch (err) {
    return h('div', { class: 'stack' }, h('h1', {}, 'That link didn’t work'),
      h('p', { class: 'lede' }, err.message),
      h('p', {}, h('a', { href: '#/check-email' }, 'Send a new confirmation link')));
  }
}

export async function unsubscribe(ctx) {
  const token = ctx.query.token;
  ctx.replace('/unsubscribe'); // keep the token out of the address bar and history
  try {
    if (!token) throw new Error('This link is incomplete. Open the link from your email again.');
    const result = await post('/reminders/unsubscribe', { token });
    return h('div', { class: 'stack' }, h('h1', {}, 'Reminders turned off'),
      h('p', { class: 'lede' }, result.detail),
      h('p', {}, 'Your licences and expiry dates are unchanged, and employers still see them. '
        + 'You can turn reminders back on under Your details in your profile.'),
      h('p', {}, h('a', { class: 'btn primary', href: ctx.me ? '#/profile' : '#/login' },
        ctx.me ? 'Go to your profile' : 'Log in')));
  } catch (err) {
    return h('div', { class: 'stack' }, h('h1', {}, 'That link didn’t work'),
      h('p', { class: 'lede' }, err.message),
      h('p', {}, h('a', { href: ctx.me ? '#/profile' : '#/login' },
        ctx.me ? 'Turn them off in your profile' : 'Log in to turn them off')));
  }
}

export async function forgot(ctx) {
  const email = input({ type: 'email', autocomplete: 'email', required: true });
  const error = errorArea();
  const wrap = h('div', { class: 'stack' });
  const form = onSubmit(h('form', { class: 'panel stack' },
    field('Email', email), error.el, h('button', { type: 'submit', class: 'btn primary' }, 'Send reset link')), error, async () => {
    await post('/auth/password-reset/request', { email: email.value });
    wrap.replaceChildren(h('h1', {}, 'Check your email'),
      h('p', { class: 'lede' }, `If there’s an account for ${email.value}, a reset link is on its way. It works for 1 hour.`),
      h('p', {}, h('a', { href: '#/login' }, 'Back to log in')));
  });
  wrap.append(h('h1', {}, 'Reset your password'),
    h('p', { class: 'lede' }, 'Enter your email and we’ll send you a link to choose a new password.'), form,
    h('p', {}, h('a', { href: '#/login' }, 'Back to log in')));
  return wrap;
}

export async function reset(ctx) {
  const token = ctx.query.token;
  ctx.replace('/reset-password');
  const password = input({ type: 'password', autocomplete: 'new-password', required: true, minlength: '10' });
  const again = input({ type: 'password', autocomplete: 'new-password', required: true });
  const error = errorArea();
  const wrap = h('div', { class: 'stack' });
  const form = onSubmit(h('form', { class: 'panel stack' },
    field('New password', password, PASSWORD_HINT), field('Type it again', again), error.el,
    h('button', { type: 'submit', class: 'btn primary' }, 'Save new password')), error, async () => {
    if (!token) throw new Error('This link is incomplete. Open the link from your email again.');
    if (password.value !== again.value) throw new Error('The two passwords don’t match.');
    await post('/auth/password-reset/confirm', { token, new_password: password.value });
    await ctx.refresh(); // every session ends on reset
    wrap.replaceChildren(h('h1', {}, 'Password saved'),
      h('p', { class: 'lede' }, 'You’ve been logged out everywhere. Log in with your new password.'),
      h('p', {}, h('a', { class: 'btn primary', href: '#/login' }, 'Log in')));
  });
  wrap.append(h('h1', {}, 'Choose a new password'), form);
  return wrap;
}

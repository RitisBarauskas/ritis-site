import type { Content, FaqContext } from './content';
import type { Prices } from '../site.config';

const en: Content = {
  meta: {
    title: 'Ritis Barauskas — an engineer who knows what to ask AI',
    description:
      'I take an idea or a prototype to a product that works and causes no trouble: a repository with rules and checks for AI agents, architecture in code, fixes before launch. Calls in Russian or broken English.',
  },
  nav: {
    label: 'Sections',
    ask: 'How I work with AI',
    models: 'Models',
    help: 'Prices',
    about: 'About me',
    theme: 'Switch theme',
    languages: 'Site language',
    cta: 'Ritis, let’s start a project',
    name: 'Ritis Barauskas',
  },
  footer: {
    label: 'Footer',
    offer: 'Public offer',
    refund: 'Refunds',
    privacy: 'Privacy',
    details: 'Business details',
  },
  hero: {
    titleHtml: 'AI is like a driving licence.<br>You have the licence, but you can’t&nbsp;drive.',
    leadHtml:
      '<b>I know not just the roads but the potholes in them, and how the car works.</b> I’ll help you take an idea or a prototype to a product that works and causes no trouble.',
    cta: 'I want results, not looks',
    ctaAsk: 'How I work with AI',
    micro: 'We talk on Google Meet, in Russian or broken English. The result lands in your repository.',
    photoAlt: 'Ritis Barauskas',
    captionHtml: 'How I look at&nbsp;“the AI said it’s all&nbsp;fine”',
  },
  ask: {
    titleHtml: 'The Room of Requirement opens to those who know what&nbsp;to&nbsp;ask',
    subHtml: 'Remember the Room of Requirement from Harry Potter? It appears only to someone who knows exactly what they need. Everyone else walks past a bare wall. AI is the same: a model will find the vulnerability if you ask the right way. <mark>If you don’t know what to look for, you will never find it.</mark>',
    codeLabel: 'Code sample',
    codeCaption: 'A typical payment handler that AI readily writes. The tests are green, the linter is happy. The code is the same on every tab, only the question changes.',
    tabsLabel: 'How to ask AI',
    tabs: { naive: 'How people usually ask', pro: 'How I ask', real: 'How it really works' },
    you: 'People ask',
    me: 'I ask',
    tell: 'I tell it',
    ai: 'AI answers',
    naive: {
      question: 'Check my payment code for bugs.',
      answer:
        'The code is neat and easy to read 👍 You could add type annotations, move the "/webhooks/payment" path into a constant and write a docstring. I don’t see any critical issues.',
      verdict: 'Zero findings. The code goes to production with a hole that lets anyone “pay” for an order with a single request.',
    },
    pro: {
      prompt: `This is a payment notification handler. The money is real, the launch is tomorrow.
Check only the following, and for each point show the line and how it fails:
1. Is the payment provider’s signature verified before any work with the data?
2. What happens if the same notification arrives twice? Providers retry delivery.
3. What happens if two notifications for one order arrive at the same time?
4. What units are amount and paid in? Where is the transaction ledger?
Don’t discuss style, types or names. If a point is fine, say so. Don’t make things up.`,
      intro: 'Found four problems. Click any of them and I’ll highlight the line.',
      findings: [
        { lines: '1-2', sev: 'r', meta: 'critical · lines 1–2', text: 'The signature is not verified. Anyone can “pay” for an order with one POST request.' },
        { lines: '4', sev: 'r', meta: 'critical · line 4', text: 'A repeated delivery means a double credit. It needs idempotency by event id.' },
        { lines: '3-5', sev: 'o', meta: 'important · lines 3–5', text: 'A race: two simultaneous notifications read the old value and overwrite each other.' },
        { lines: '4', sev: 'y', meta: 'worth fixing · line 4', text: 'The units are not reconciled and there is no ledger. Later no one can tell what happened to the money.' },
      ],
      verdict: 'Same code, same model. A different question.',
      next: 'Truth is, I don’t ask like that either →',
    },
    real: {
      preface: 'If you have read this far',
      confessHtml: '<b>To tell the truth, I don’t ask like that either.</b> Otherwise my productivity would drop below zero.',
      text: 'I set the constraints, working rules and code requirements up front. So the agent comes up with these questions itself and asks them of itself when it cross-checks its work.',
      rulesCaption: 'Project rules. Set once, before the first line of code',
      rulesHtml: `<span class="c"># CLAUDE.md, excerpt</span>
<span class="h">## Money</span>
- The balance changes only through the transaction ledger.
- Amounts are integers in cents, the currency is explicit.
<span class="h">## Incoming notifications</span>
- The signature is verified before the body is read.
- A repeated delivery does not change the result:
  idempotency by event id.
<span class="h">## Before handing in a task</span>
- Cross-check: ask yourself about retries,
  races and access rights, answer with the line.
- Found a broken rule? Fix it, don’t describe it.`,
      request: 'Write a payment notification handler.',
      intro: 'The draft on the left breaks the project rules in four places. Fixed before handing in:',
      findings: [
        { lines: '1-2', meta: 'fixed · lines 1–2', text: 'The payment provider’s signature is verified before the body is read.' },
        { lines: '4', meta: 'fixed · line 4', text: 'A repeated notification with the same event id is ignored.' },
        { lines: '3-5', meta: 'fixed · lines 3–5', text: 'An atomic update instead of “read, change, save”.' },
        { lines: '4', meta: 'fixed · line 4', text: 'The amount is in cents; the balance changes through the ledger.' },
      ],
      verdict: 'The questions are the same, but it isn’t me asking them. The agent asks itself, on every task.',
    },
    statementHtml:
      'I don’t read code line by line: today AI does it faster and more carefully. <mark>My job is to know what to ask, which constraints to set and which finding to trust.</mark>',
    whyTitle: 'Why AI says “everything is great”',
    why: [
      { title: 'It answers exactly the question', text: 'Ask “are there any bugs” and you get a list of trifles. About signatures, retries and races it stays silent until you ask about them.' },
      { title: 'It doesn’t know your context', text: 'AI doesn’t know that the money is real, that the provider retries notifications and that a thousand users arrive tomorrow. That knowledge has to be given to it.' },
      { title: 'It wants to please', text: 'Models tend to agree with you and sound confident even when they are wrong. Without constraints you get a compliment instead of a review.' },
    ],
  },
  veritas: {
    titleHtml: 'You can put my questions to&nbsp;your own code',
    textHtml: 'I built <b>Veritas</b> for that. Give it a link to a GitHub or GitLab repository and you get a report: <b>what will break, where the holes are and what to fix first</b>.',
    termsHtml: '<mark>One check every 30 days is free.</mark> You sign in to use it, and for now the site and the report are in Russian.',
    link: 'Check a repository',
    sample: {
      caption: 'This is what a finding looks like. The example is made up.',
      grade: 'Critical',
      title: 'The payment webhook does not verify the signature',
      parts: [
        { title: 'How it breaks', text: 'Anyone who learns the address can send “paid” with someone else’s order number. The order closes, and no money comes.' },
        { title: 'What to do', text: 'Verify the signature before parsing the body.' },
      ],
    },
  },
  models: {
    titleHtml: 'A tractor, a helicopter and a speedboat are all transport. But&nbsp;to&nbsp;the airport you take a&nbsp;taxi',
    subs: [
      'If you need to get yourself and a suitcase from home to the airport, car sharing or a taxi is the better deal. You can take your own car: you will overpay for parking at the terminal, but you travel in comfort and on your own wheels.',
      'AI is the same. Models differ, tasks differ, and so do the price and the result.',
    ],
    vehicles: [
      { title: 'Taxi and car sharing', eq: 'an AI chat or a ready-made service', text: 'Get in and go, pay per ride. For one-off tasks: a letter, a text, sketching an idea, making sense of someone else’s code.', when: 'The car is not yours: someone else’s rules, someone else’s prices, and your data rides in someone else’s car.' },
      { title: 'Your own car', eq: 'an AI agent in the editor + a repository with rules', text: 'More expensive at the start, and every month there is “parking at the terminal”: subscriptions and tokens. But the agent knows your project and your rules.', when: 'For a product you will be building for a long time.' },
      { title: 'Tractor', eq: 'a pipeline of agents, your own model, fine-tuning', text: 'Powerful, it will plough through anything. But if you are going to the airport, it is slow, expensive and funny.', when: 'When the task really is heavy and repeats thousands of times.' },
      { title: 'Helicopter', eq: 'the most powerful model for every trifle', text: 'It gets there fast and in style. But the bill for a fixed typo will look like a flight.', when: 'Fine for hard decisions. For routine work you overpay.' },
      { title: 'Speedboat', eq: 'a tool made for a different environment', text: 'Say, a no-code builder where money, access rights and load are at stake. A great speedboat, just the wrong road.', when: 'When “everyone does it”, but your task is a different one.' },
    ],
    // Anthropic's list prices of December 2026: look again when they change.
    costHtml: 'Claude Haiku 5.5 reads a million tokens for as little as 10 cents. Claude Opus 5.5 charges 4 dollars. Same vendor, <mark>up to 40 times the price</mark>.',
    wiring: 'A light model is often enough, and sometimes saving on the model costs more than the model itself. I wire models into the code for your task: where a cheap one will do, where you need the flagship and where you need no AI at all. The cost is worked out in the README.',
  },
  offers: {
    title: 'What it costs',
    subHtml: '<mark>You pay for the result, not for my time</mark>: every format ends with code in your repository.',
    cards: {
      start: {
        title: 'Technical start',
        priceNote: '5 working days',
        desc: 'At the meeting we get to grips with the task and the goals. Then I put together a repository to build it from: on your own, with AI agents or with a contractor.',
        itemsHtml: [
          'The scope of work written down in the repository: what will be done and how to check it',
          'A project skeleton for your task',
          'Rules and constraints for AI agents, checks in CI',
          'A README on how to carry on',
        ],
        cta: 'Book a meeting',
      },
      foundation: {
        title: 'Foundation: from idea to repository',
        priceNote: '2–3 weeks',
        desc: 'I set up the project so that you can keep building it on your own with AI agents or hand it to any contractor and check their work.',
        itemsHtml: [
          'Requirements and user scenarios in the repository, next to the code',
          'Architecture and stack in code from the start, as a working skeleton',
          'Models and tools wired in where they are needed, the monthly cost worked out in the README',
          'Rules, constraints and code requirements for AI agents, CI checks and the first tests',
          'Stages and deadlines written down as tasks in the repository',
        ],
        cta: 'Discuss at a meeting',
      },
      launch: {
        title: 'Launch preparation',
        priceNote: 'up to 7 working days',
        desc: 'Everything works in a demo. The trouble starts when real users, money and data arrive: repeated payments, leaks, “why was the customer charged twice”. AI looks for it with my questions and constraints, and I fix what it finds right in your repository.',
        itemsHtml: [
          'Secrets and keys out of the code, access rights kept to a minimum',
          'Linter, tests and security checks in CI',
          'Critical issues in payments, data and where modules meet, fixed in pull requests',
          'Rules for AI agents so the bugs don’t come back',
        ],
        cta: 'Discuss at a meeting',
      },
      subscription: {
        title: 'Development subscription',
        priceNote: 'for those who build on their own',
        desc: 'You build, I write code alongside you: architecture, quality, rules for AI agents. So that in six months you don’t have to rewrite everything.',
        itemsHtml: [
          'Development on agreed tasks every month: commits and pull requests to your repository',
          'Rules for AI agents and CI checks grow with the project',
          'I fix whatever breaks the architecture',
        ],
        cta: 'Discuss at a meeting',
      },
    },
    noteHtml: (prices: Prices) =>
      `The Foundation and the subscription begin with the technical start for ${prices.start}. <b>Its price counts towards the package</b> if you order it. I can propose the scope and the price of a package after the technical start.`,
    paymentNote: 'You pay after the meeting, by a link I send you: in euros, by bank card. If your card is in another currency, your bank sets the exchange rate.',
  },
  honest: {
    titleHtml: 'I can build products.<br>I can’t sell&nbsp;them',
    subs: [
      'I can build products from idea to launch that work and cause no trouble. But I can’t sell them. That is why you haven’t heard of my own projects.',
      'Then again… if you ended up here, maybe it’s not all that bad.',
    ],
    cta: 'I want to start!',
    yesTitle: 'What I help with',
    yes: [
      'a product that holds up to real users, money and data',
      'an architecture you won’t have to rewrite in six months',
      'AI that does what you need, not what you happened to ask for',
      'a project in a repository you can hand to any contractor and check their work',
    ],
    noTitle: 'Wrong address if you need',
    no: ['to work out what to sell and how', 'your first million or your first customers', 'promotion, marketing, funnels', 'someone to tell you everything is great'],
    note: 'Promotion and sales are not my field. But once you find someone who can sell, the product won’t fall apart in their hands.',
  },
  process: {
    title: 'How it goes',
    steps: [
      { title: 'A request', text: 'You fill in a short form: what the project is and when it suits you to meet. Nothing to pay. Within a working day I write to you and we agree on the time.' },
      { title: 'A Google Meet meeting', text: 'We get to grips with the task and the goals, in Russian or broken English. Recorded if you wish.' },
      { title: 'Agreement and payment', text: 'We agree on the format and the deadline. If it all suits you, I send a payment link.' },
      { title: 'The repository', text: 'Code, rules and checks for AI agents, and a README on how to carry on. Each format states its deadline.' },
    ],
  },
  about: {
    photoAlt: 'Ritis Barauskas',
    title: 'My name is Ritis Barauskas',
    parasHtml: [
      '<b>More than seven years in software development</b>, in lead roles at Russian and international companies.',
      'Since 2022, a mentor and reviewer at Yandex Practicum: <b>more than 2,500 reviewed student projects</b> and <b>almost a thousand graduates</b> who went from zero to junior developer under my mentoring. <mark>I have seen thousands of times where code breaks</mark> for those who are just starting, and I know which constraints prevent it.',
      'I work with AI agents every day. I know what each model can do, what it costs and where you still can’t do without an engineer.',
    ],
    expect: 'What to expect from me',
    promisesHtml: [
      'Not “ship it now, refactor later”. <b>A bad plan I rework before we start.</b>',
      'If an idea or code is bad, <b>I say so directly</b> and explain why.',
      'A good solution usually <b>removes what is superfluous</b> rather than adding one more layer.',
      'Everything I do stays in your repository with a README: <b>you can carry on without me</b>.',
    ],
  },
  channel: {
    title: 'I show how I do it myself',
    sub: 'My channel is called Ritis Do It, on YouTube and Telegram, in Russian. I show honestly which questions I ask models and what they find, take projects from start to finish, go through viewers’ repositories and fix mistakes. The first series is a trading bot: how to write it properly, set constraints and not lose money on a bug.',
    teardown: 'Have a repository you don’t mind showing to everyone? Send me the link. If it suits a video, I’ll take it apart for free.',
    caption: 'When I found passwords right in the repository',
  },
  faq: {
    title: 'What people usually ask',
    items: [
      { q: 'How is this better than asking ChatGPT or Claude myself?', a: () => 'It isn’t, if you know what to ask. AI will answer any question. All the work is knowing which question to ask. I turn the questions you didn’t know existed into rules and checks in your repository: AI agents work within them, and CI catches where AI sounds confident but is wrong.' },
      { q: 'Will you read my code yourself?', a: () => 'Not line by line, and there is no need: today AI does it faster and more carefully. My job is to give it the right questions and constraints, check every finding, weed out the false ones and fix what matters in your repository.' },
      { q: 'Which models do you wire in?', a: () => 'Whatever fits the task and the budget. The price of a light and a flagship model from the same vendor differs by dozens of times, and paying for a flagship model on routine work soon adds up. In the technical start and the Foundation I wire models into the code and leave the cost worked out in the README.' },
      { q: 'Do I need to understand programming?', a: () => 'No. With founders I speak the language of business: money, deadlines, risks. With developers, the language of code.' },
      { q: 'What should I prepare for the meeting?', a: () => 'Describe the task briefly and send everything you have: a link to the repository, mock-ups, documents. The more you send in advance, the more precise the result.' },
      { q: 'In what language?', a: () => 'In Russian or in broken English.' },
      { q: 'How do I pay?', a: ({ prices }: FaqContext) => `After the meeting, once we have agreed on everything: I send you a payment link. Payment is in euros by bank card: the technical start is ${prices.start}, launch preparation is ${prices.launch}. The Foundation and the subscription begin with the technical start; its price counts towards the package if you order it.` },
      { q: 'What if I change my mind?', a: ({ refund }: FaqContext) => `Before you pay, you owe nothing. After that, you can withdraw at any time until the result is delivered. How much comes back depends on what has already been done for the order. It is all set out in the <a href="${refund}">refund terms</a>.` },
    ],
  },
  final: {
    title: 'Show me your idea or prototype',
    textHtml: 'We begin with a free meeting. <mark>Within 5 working days</mark> of the payment you will have a repository to build it from.',
    cta: 'Start my project',
    write: 'or write to me:',
  },
  formats: {
    start: 'Technical start',
    foundation: 'Foundation: from idea to repository',
    launch: 'Launch preparation',
    subscription: 'Development subscription',
  },
  dialog: {
    title: 'Book a meeting',
    lead: 'We meet on Google Meet and get to grips with the task. It is free: you pay only if we agree on the work.',
    close: 'Close',
    name: 'Your name',
    contact: 'Email or Telegram',
    time: 'When does it suit you?',
    timePlaceholder: 'for example, weekdays after 18:00, Berlin time',
    about: 'Tell me about the project',
    aboutPlaceholder: 'What needs to be done. Links to the repository, mock-ups and documents, if any',
    format: 'What are you interested in?',
    undecided: 'Not sure yet',
    honeypot: 'Additional',
    send: 'Book a meeting',
    orWrite: 'Or write to me:',
    noteHtml: (privacy: string) =>
      `Within a working day I write to you and we agree on the time. What happens to the data in this form is in the <a href="${privacy}" target="_blank">privacy policy</a>.`,
    doneTitle: 'I have your request',
    doneText: 'Within a working day I will write to the contact from your form, and we will agree on the time of the meeting.',
  },
  payment: {
    title: 'Payment — ritis.dev',
    heading: 'Payment',
    lead: 'This is where you pay for the work we agreed on at the meeting.',
    formatLabel: 'Format',
    name: 'Your name',
    contact: 'Email or Telegram',
    email: 'Email for the payment service',
    honeypot: 'Additional',
    consentHtml: (offer: string, privacy: string) =>
      `I accept the <a href="${offer}" target="_blank">public offer</a> and have read the <a href="${privacy}" target="_blank">privacy policy</a>`,
    startNowHtml: (refund: string) =>
      `I ask for the work to start right after payment. If I withdraw, I pay for the stages already delivered to the repository and for the services bought for the order; once the result is delivered, I can no longer withdraw, except for its defects. <a href="${refund}" target="_blank">Refund terms</a>`,
    note: 'Payment in euros by bank card; if your card is in another currency, your bank sets the exchange rate. The payment is taken by Lava (Lavalane LTD, Cyprus), which asks for your email. After payment I write to you and start the work.',
  },
  bookingPage: {
    title: 'Booking — ritis.dev',
    description: 'The payment status of a booking.',
    checkingText: 'This takes a few seconds.',
    retry: 'Pay again →',
    resume: 'Back to the payment →',
    home: 'Home page',
    transfer: { holder: 'Recipient', account: 'Account (IBAN)', bank: 'Bank', swift: 'SWIFT', amount: 'Amount', reference: 'Payment reference', due: 'Must arrive by' },
  },
  legal: {
    revised: (date: string) => `Revised ${date}`,
    notCounted: 'Do not count my visits',
    merchantName: 'Individual Entrepreneur Ritis Barauskas',
    registry: 'National Agency of Public Registry of Georgia',
    country: 'Georgia',
    requisites: {
      seller: 'Contractor',
      registryId: 'Identification number',
      country: 'Country of registration',
      email: 'Email',
    },
  },
};

export default en;

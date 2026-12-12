# Why open weights matter

An open-weight model is one whose trained weights are published, so anyone can download it, run it
on their own computer, study it and build on it. (How that differs from a fully open-source model:
[What is Open Model Index?](what-is-omi.md#open-weight-and-open-source-models)) This page explains
why it matters that such models stay available, and why Open Model Index exists.

## Expression

People use AI models to write, translate, research and make art. A hosted model answers through its
provider, who decides what it will and will not help with, and those rules can change at any time.
A model you run yourself does not need anyone's permission for each request.

These rules also travel across borders. The Oversight Board tested commercial chatbots and found
that they refused politically critical requests about restrictive countries more often than similar
requests about other countries. It warns that AI tools could end up exporting the speech norms of
restrictive governments, and calls for more transparency and independent oversight. Open weights
add another check: anyone can inspect, compare and adjust a model they can download.

## Autonomy

With the weights on your own machine, you choose the model, the version and the settings, and you
can keep using a version after its publisher has moved on. Researchers can reproduce results, and
small groups can adapt a model to a language or field that large providers do not serve.

## Privacy

A model running on your own computer does not send your prompts or documents to anyone. For
medical, legal, journalistic or personal work, that can decide whether AI can be used at all.

## Infrastructure that no single platform controls

Most open-weight models are downloaded from a few large hosting platforms. If a platform removes a
model, changes its terms or shuts down, the model can become hard to find, even when its license
allows sharing and copies exist elsewhere.

That is the motivation for Open Model Index. Knowledge that may lawfully be shared should stay
findable, and finding it should not depend on one company's decisions. OMI does not host models. It
keeps a shared list of signed records saying which releases exist and where copies can be found,
and independent nodes each keep a full copy. No single platform can quietly remove an entry from
every copy or put access to the list behind an account. The list lasts as long as people keep
running nodes and keeping copies.

## Is publishing model weights protected speech?

This is debated and unsettled, and laws differ from country to country.

- Coin Center argues that, under the US First Amendment, publishing an open model is protected
  speech in the same way as publishing open-source software: it makes information available for
  others to use. It adds that the law usually regulates professionals acting for a client, not people
  who publish information.
- An article in Lawfare does not decide whether weights are speech. It argues that any US system for
  licensing the publication of weights, such as export controls, should include First Amendment
  safeguards anyway: written standards, deadlines for decisions and review by courts.

## Safety

Openly released models can also be misused, and there are serious debates about where limits should
be. OMI does not settle them. It lists only releases whose licenses permit redistribution, shows who
claimed what, and leaves each node operator to decide what their node lists.

## Further reading

- Coin Center:
  [Publishing an open AI model is protected speech](https://p2p.coincenter.org/p/publishing-an-open-ai-model-is-protected).
  The case that publishing models is protected speech, by comparison with open-source software.
- Lawfare:
  [A First Amendment Approach to Regulating AI Model Weights](https://www.lawfaremedia.org/article/a-first-amendment-approach-to-regulating-ai-model-weights).
  Procedural safeguards for any licensing of model weights, whether or not weights are speech.
- Oversight Board:
  [An Export We Don't Want: How AI Models May Be Globalizing Restrictions On Our Speech](https://www.oversightboard.com/news/an-export-we-dont-want-how-ai-models-may-be-globalizing-restrictions-on-our-speech/).
  A test of commercial chatbots that found more refusals of criticism aimed at restrictive countries.

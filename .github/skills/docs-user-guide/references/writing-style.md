<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# Writing Style

One writing style for every page type. It is based on a subset of [ASD-STE100](https://www.asd-ste100.org/) (Simplified Technical English). This is not strict STE: its dictionary has no software terms such as "container" or "endpoint", so use the terms the project already uses.

## Length

- **Instruction steps:** 20 words or fewer.
- **Descriptive sentences:** 25 words or fewer.
- **Paragraphs:** 6 sentences or fewer, and one topic for each paragraph.

## Sentences

- **One idea in each sentence.** Write "The parser reads the frame. The parser sends the labels to the broker." as two sentences.
- **One instruction in each step.** Write "Open the file. Add the line." as two steps. Start each step with a verb in the command form: "Run `make build`."
- **Active voice.** Write "The router sends the request to the model server", not "The request is sent by the router".
- **Name the actor.** Say which part does each action. Do not write "the data is processed".
- **Keep articles.** Write "Open the file", not "Open file".
- **Warnings:** start a warning with a command or a condition: "Do not remove the volume. The command deletes your data."

## Words

- **Simple verbs.** Use "use", not "leverage"; "make", not "instantiate"; "start", not "orchestrate"; "send", not "dispatch".
- **One word for one meaning.** Pick one name for each thing and use it in every page, diagram, and heading. Do not switch between "container" and "image", or "model server" and "inference backend", for the same thing.
- **Short noun groups.** Use 3 nouns or fewer in a row. Write "settings for the model server", not "model server configuration settings file".
- **Common words.** Write "use", not "utilize"; "near", not "in close proximity"; "allow", not "enable" when you can. Do not use words such as "advertise", "reachable", "wired", or "rejects" when a simple word works ("show", "can connect", "set up", "refuses").
- **No idioms and no marketing words.** Write "works with", not "plays nicely with". Do not write "seamless", "powerful", "robust", "comprehensive", or "under the hood".

## Verb forms

- Use the command form for steps, the simple present for how the product works, the simple past for what happened, and the simple future for what happens next.
- Do not write "has been run", "has read", or "is running".
- Use an "-ing" word only as a name, for example "the logging service". A heading can use an "-ing" noun ("Streaming").

## Facts

- **Only state facts you checked.** Do not write numbers for time, speed, size, or capacity unless you measured them. If you did not measure, write "large" or "small".
- **Tell the user what will happen.** Write "The command takes about 5 minutes and downloads 2 GB", not "This may take some time". Only if you measured it.

## Check before finishing

- Is any step longer than 20 words, or any description longer than 25 words? Split it.
- Is any sentence in passive voice, or does any step have more than one action? Rewrite it.
- Does the same thing have two names? Pick one.
- Does any sentence use a word such as "utilize", "seamless", or "robust"? Use a simple word or remove it.

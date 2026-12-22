<!--
SPDX-FileCopyrightText: (C) 2026 Intel Corporation
SPDX-License-Identifier: Apache-2.0
-->

# API Reference Page

Write or check an `api-reference.md` page. It lists the endpoints of a service, with one example for each. Most services in the Open Edge Platform repositories have this page.

This reference covers the layout of the page. The code is the source of truth for routes, parameters, and responses.

Follow `writing-style.md` for the text. The docs-folder rules in `SKILL.md` apply.

## Page rules

1. **Title.** Use "API Reference" as the one H1.
2. **Base URL.** Start with the base URL and the default port, for example: Base URL: `http://127.0.0.1:8010` (default). Say what the response format is, and name any response header that a client must read.
3. **One section for each endpoint.** Use an H2 for each endpoint. Write the method and the path in code format: `GET /health`. Use the order of the code or the order of use.
4. **Fixed parts.** In each section, say what the endpoint does in one sentence. Then give the request parameters, one request example, and one response example. Add the error responses that a client must handle.
5. **Take facts from the code.** Check each route, parameter, default, and status code in the source or in the OpenAPI file. Do not invent a field or a response.
6. **Related endpoints.** Put endpoints for one feature next to each other. Use an H3 for a variant of an endpoint, for example an option or a streaming mode.
7. **Do not copy the spec.** If the service publishes an OpenAPI file or a Swagger page, show the 3-5 main endpoints and link to the spec for the rest.
8. **End with resources.** Add a "Supporting Resources" section with links to the OpenAPI file, the Swagger page, and the Get Started page.

## Page shape

````markdown
<SPDX comment. Add the meta block only if the neighbouring pages have one.>

# API Reference

Base URL: `<URL>` (default).

<What the responses look like, and any header a client must read.>

## `<METHOD> <path>`

<One sentence: what the endpoint does.>

Request:

```bash
<example request>
```

Response:

```json
<example response>
```

## Supporting Resources

- [<OpenAPI file or Swagger page>](<path or URL>)
- [Get Started](<path>)
````

## Check before finishing

- Does each endpoint in the page exist in the code?
- Does each endpoint in the code have a section? List the ones you left out in your reply.
- Does each section have a request example and a response example?
- Did you invent a field, a default, or a status code? Remove it or check it.
- Does the page link to the OpenAPI file or the Swagger page, if the service has one?

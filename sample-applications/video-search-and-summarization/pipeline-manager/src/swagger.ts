// SPDX-FileCopyrightText: (C) 2026 Intel Corporation
// SPDX-License-Identifier: Apache-2.0
import { INestApplication } from '@nestjs/common';
import { DocumentBuilder, SwaggerModule } from '@nestjs/swagger';

// Swagger UI has no option for the file dialog's "accept" filter, so set it on
// the multipart "video" inputs as they render. The server still validates.
export const SWAGGER_MP4_PICKER_JS = `
(function () {
  var selector = '[data-property-name="video"] input[type="file"]';
  function apply() {
    document.querySelectorAll(selector).forEach(function (input) {
      if (input.getAttribute('accept') !== '.mp4,video/mp4') {
        input.setAttribute('accept', '.mp4,video/mp4');
      }
    });
  }
  new MutationObserver(apply).observe(document.documentElement, {
    childList: true,
    subtree: true,
  });
  apply();
})();
`;

export function setupSwagger(app: INestApplication): void {
  const config = new DocumentBuilder()
    .setTitle('Pipeline Manager')
    .setDescription('Pipeline Manager API')
    .setVersion('1.0')
    .addTag('pipeline')
    .addServer('/', 'Direct access to the pipeline-manager port (e.g. :3001)')
    .addServer('/manager', 'Behind the nginx gateway (e.g. :12345/manager)')
    .build();

  const documentFactory = () => SwaggerModule.createDocument(app, config);
  SwaggerModule.setup('docs', app, documentFactory(), {
    jsonDocumentUrl: 'swagger/json',
    yamlDocumentUrl: 'swagger/yaml',
    customJsStr: SWAGGER_MP4_PICKER_JS,
  });
}

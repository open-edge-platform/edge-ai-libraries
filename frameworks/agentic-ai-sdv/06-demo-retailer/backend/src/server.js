// Copyright (C) 2026 Intel Corporation
// SPDX-License-Identifier: MIT

require('dotenv').config();
const express = require('express');
const cors = require('cors');
const helmet = require('helmet');
const rateLimit = require('express-rate-limit');

const productRoutes = require('./routes/products');
const categoryRoutes = require('./routes/categories');
const transactionRoutes = require('./routes/transactions');
const staffRoutes = require('./routes/staff');
const simulatorRoutes = require('./routes/simulator');
const settingsRoutes = require('./routes/settings');
const mcpRoutes = require('./routes/mcp');
const chatRoutes = require('./routes/chat');
const voiceRoutes = require('./routes/voice');
const metricsRoutes = require('./routes/metrics');
const videoMonitorRoutes = require('./routes/video-monitor');
const activeExperience = require('./services/active-experience');

const app = express();
const PORT = process.env.PORT || 3000;

// Security middleware
app.use(helmet());
app.use(cors({
  origin: ['http://localhost:4200'],
  methods: ['GET', 'POST', 'PUT', 'DELETE'],
  allowedHeaders: ['Content-Type', 'X-Experience']
}));

// Rate limiting
const limiter = rateLimit({
  windowMs: 15 * 60 * 1000,
  max: 1000
});
app.use(limiter);

// Body parsing
app.use(express.json({ limit: '10mb' }));

// Experience middleware - extracts experience from header or query.
// Requests that state an experience also update the process-wide "active
// experience" so the agent's MCP server (a separate host process, with no
// access to these headers) can follow the UI's Grocery/Café toggle.
app.use((req, res, next) => {
  const requested = req.headers['x-experience'] || req.query.experience;
  req.experience = requested || activeExperience.DEFAULT_EXPERIENCE;
  if (requested) activeExperience.setActiveExperience(requested);
  next();
});

// Which experience the UI is currently on - polled by mcp-server.js
app.get('/api/experience', (req, res) => {
  res.json(activeExperience.getActiveExperienceState());
});

// Routes
app.use('/api/products', productRoutes);
app.use('/api/categories', categoryRoutes);
app.use('/api/transactions', transactionRoutes);
app.use('/api/staff', staffRoutes);
app.use('/api/simulator', simulatorRoutes);
app.use('/api/settings', settingsRoutes);
app.use('/api/mcp', mcpRoutes);
app.use('/api/chat', chatRoutes);
app.use('/api/voice', voiceRoutes);
app.use('/api/metrics', metricsRoutes);
app.use('/api/video-monitor', videoMonitorRoutes);

// Health check
app.get('/api/health', (req, res) => {
  res.json({ status: 'ok', timestamp: new Date().toISOString() });
});

// Error handling
app.use((err, req, res, next) => {
  console.error(err.stack);
  res.status(500).json({ error: 'Internal server error' });
});

app.listen(PORT, '127.0.0.1', () => {
  console.log(`POS Backend running at http://127.0.0.1:${PORT}`);
});

module.exports = app;

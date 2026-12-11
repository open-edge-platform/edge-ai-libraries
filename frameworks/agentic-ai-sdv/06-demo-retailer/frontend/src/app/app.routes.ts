// Copyright (C) 2026 Intel Corporation
// SPDX-License-Identifier: MIT

import { Routes } from '@angular/router';
import { PosComponent } from './pages/pos/pos.component';
import { TransactionsComponent } from './pages/transactions/transactions.component';
import { SimulatorComponent } from './pages/simulator/simulator.component';
import { ConfigComponent } from './pages/config/config.component';
import { ChatComponent } from './pages/chat/chat.component';
import { VideoMonitorComponent } from './pages/video-monitor/video-monitor.component';

export const routes: Routes = [
  { path: '', redirectTo: 'pos', pathMatch: 'full' },
  { path: 'pos', component: PosComponent },
  { path: 'transactions', component: TransactionsComponent },
  { path: 'simulator', component: SimulatorComponent },
  { path: 'chat', component: ChatComponent },
  { path: 'video-monitor', component: VideoMonitorComponent },
  { path: 'config', component: ConfigComponent }
];

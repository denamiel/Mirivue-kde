// SPDX-License-Identifier: MIT
#pragma once
#include <QString>
class QApplication;
QString readAdminDirectoryRequest();
int runAdminReadWindow(QApplication &app, const QString &path);

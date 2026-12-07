package com.blazar.android.agent;

/** Pure presentation policy. No side effects, permission or transport changes. */
final class SetupStatus {
    enum Step { PAIR, NOTIFICATIONS, START, CONTROL, CHECK }
    private SetupStatus(){}
    static Step next(boolean paired,boolean notifications,boolean running,boolean control){
        if(!paired)return Step.PAIR;
        if(!notifications)return Step.NOTIFICATIONS;
        if(!running)return Step.START;
        if(!control)return Step.CONTROL;
        return Step.CHECK;
    }
    static String label(Step step){
        switch(step){
            case PAIR:return "Получить код подключения";
            case NOTIFICATIONS:return "Разрешить уведомления";
            case START:return "Запустить Agent";
            case CONTROL:return "Разрешить удалённые команды";
            default:return "Проверить подписанную связь";
        }
    }
    static String description(Step step){
        switch(step){
            case PAIR:return "Открой страницу владельца, выбери имя устройства и получи одноразовый код. Введи код только здесь.";
            case NOTIFICATIONS:return "Уведомление Android необходимо для видимой фоновой службы.";
            case START:return "Запусти фоновое соединение. Запуск сам по себе не включает удалённые команды.";
            case CONTROL:return "Разреши команды своего подключённого MCP-клиента. Экран, файлы и Termux имеют отдельные разрешения.";
            default:return "Настройка завершена. Проверка heartbeat не гарантирует, что каждая будущая команда будет доставлена.";
        }
    }
    static String connection(boolean paired,boolean running,String status){
        if(!paired)return "Не привязано";
        if(!running)return "Agent остановлен";
        if("Online - signed heartbeat OK".equals(status))return "Heartbeat подтверждён";
        if(status!=null&&status.startsWith("Offline"))return "Ожидает сеть";
        if(status!=null&&status.startsWith("Retry"))return "Восстанавливает соединение";
        return "Подключается";
    }
}

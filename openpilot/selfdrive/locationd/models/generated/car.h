#pragma once
#include "rednose/helpers/ekf.h"
extern "C" {
void car_update_25(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_24(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_30(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_26(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_27(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_29(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_28(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_update_31(double *in_x, double *in_P, double *in_z, double *in_R, double *in_ea);
void car_err_fun(double *nom_x, double *delta_x, double *out_8915787360473543346);
void car_inv_err_fun(double *nom_x, double *true_x, double *out_6947442446622693276);
void car_H_mod_fun(double *state, double *out_3915375183282538117);
void car_f_fun(double *state, double dt, double *out_8434982008934914079);
void car_F_fun(double *state, double dt, double *out_3819147273868264887);
void car_h_25(double *state, double *unused, double *out_303213511435387109);
void car_H_25(double *state, double *unused, double *out_2764320936553766794);
void car_h_24(double *state, double *unused, double *out_7477436593008546893);
void car_H_24(double *state, double *unused, double *out_591671337548267228);
void car_h_30(double *state, double *unused, double *out_146026843084257964);
void car_H_30(double *state, double *unused, double *out_5282653895061015421);
void car_h_26(double *state, double *unused, double *out_5108406840765551196);
void car_H_26(double *state, double *unused, double *out_977182382320289430);
void car_h_27(double *state, double *unused, double *out_2578742329048439243);
void car_H_27(double *state, double *unused, double *out_3107890583260590510);
void car_h_29(double *state, double *unused, double *out_9166570255524734406);
void car_H_29(double *state, double *unused, double *out_5792885239375407605);
void car_h_28(double *state, double *unused, double *out_3182058213724916760);
void car_H_28(double *state, double *unused, double *out_710486222305877031);
void car_h_31(double *state, double *unused, double *out_6060380466866428752);
void car_H_31(double *state, double *unused, double *out_1603390484553640906);
void car_predict(double *in_x, double *in_P, double *in_Q, double dt);
void car_set_rotational_inertia(double x);
void car_set_center_to_front(double x);
void car_set_center_to_rear(double x);
void car_set_stiffness_front(double x);
void car_set_stiffness_rear(double x);
}